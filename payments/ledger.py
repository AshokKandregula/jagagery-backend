"""How an online payment is started, proven and recorded.

Every result, from the checkout window, a webhook, a repeated start or the
reconcile_payments command, goes through `record_payments`. Razorpay is never called
inside a transaction. Locks are taken in one order: order, payment, stock.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from orders.models import Order
from orders.stock import return_stock

from . import gateway
from .models import Payment, PaymentAttempt, may_be_paid
from .paise import to_paise
from .signatures import checkout_signature_ok

logger = logging.getLogger(__name__)

# After the time to start paying, a window already open still gets this long to finish.
RELEASE_GRACE = timedelta(minutes=15)

# A payment only moves forward. A failed one can still succeed: banks answer late.
_PROGRESS = [
    PaymentAttempt.Status.CREATED,
    PaymentAttempt.Status.FAILED,
    PaymentAttempt.Status.AUTHORIZED,
    PaymentAttempt.Status.CAPTURED,
    PaymentAttempt.Status.REFUNDED,
]


class PaymentRefused(Exception):
    """A request we will not carry out. The message is fit to show to the person asking."""


def start_online_payment(order: Order) -> Payment:
    """Give the order a Razorpay order to pay, or find out that it is already paid."""
    payment = Payment.objects.select_related('order').filter(order=order).first()
    if payment and payment.razorpay_order_id and payment.status != Payment.Status.PAID:
        payment = ask_razorpay(payment)
    if payment and payment.status == Payment.Status.PAID:
        return payment
    if payment is None or payment.razorpay_order_id is None:
        _refuse_unless_payable(order)
        razorpay_order_id = gateway.create_order(
            amount_paise=to_paise(order.total),
            currency=settings.RAZORPAY_CURRENCY,
            receipt=order.code,
        )
        return _attach_razorpay_order(order, razorpay_order_id)
    _refuse_unless_payable(payment.order)
    Payment.objects.filter(pk=payment.pk, status=Payment.Status.FAILED).update(
        status=Payment.Status.PENDING,
    )
    payment.refresh_from_db()
    return payment


def _refuse_unless_payable(order):
    if not may_be_paid(order):
        raise PaymentRefused('This order can no longer be paid. Please place it again.')


@transaction.atomic
def _attach_razorpay_order(order, razorpay_order_id):
    """Keep the first Razorpay order; one opened by a request that came second is never used."""
    locked = Order.objects.select_for_update().get(pk=order.pk)
    _refuse_unless_payable(locked)
    payment, _ = Payment.objects.select_for_update().get_or_create(order=locked, defaults={
        'provider': Payment.Provider.RAZORPAY, 'amount': locked.total,
    })
    if payment.razorpay_order_id is None:
        payment.razorpay_order_id = razorpay_order_id
        payment.currency = settings.RAZORPAY_CURRENCY
        payment.provider_ref = ''
        payment.save(update_fields=['razorpay_order_id', 'currency', 'provider_ref'])
    return payment


def confirm_payment(payment: Payment, *, razorpay_payment_id: str, signature: str) -> Payment:
    """Check the checkout window's proof, then ask Razorpay what really happened."""
    if payment.status == Payment.Status.PAID:
        return payment
    is_signed = payment.razorpay_order_id is not None and checkout_signature_ok(
        razorpay_order_id=payment.razorpay_order_id,
        razorpay_payment_id=razorpay_payment_id,
        signature=signature,
        secret=settings.RAZORPAY_KEY_SECRET,
    )
    if not is_signed:
        raise PaymentRefused('This payment could not be verified.')
    return record_payments(payment.pk, [gateway.fetch_payment(razorpay_payment_id)])


def ask_razorpay(payment: Payment) -> Payment:
    """Record everything Razorpay knows about this payment."""
    return record_payments(payment.pk, gateway.fetch_order_payments(payment.razorpay_order_id))


@transaction.atomic
def record_payments(payment_pk: int, results: list[gateway.GatewayPayment]) -> Payment:
    """Write what Razorpay reported. Safe to repeat, and in any order."""
    order = Order.objects.select_for_update().get(payment=payment_pk)
    payment = Payment.objects.select_for_update().get(pk=payment_pk)
    payment.order = order
    for result in results:
        if result.razorpay_order_id != payment.razorpay_order_id:
            raise PaymentRefused('This payment belongs to another order.')
        _record_attempt(payment, result)
        _apply(payment, result)
    return payment


def _record_attempt(payment, result):
    attempt = PaymentAttempt.objects.filter(razorpay_payment_id=result.id).first()
    if attempt is None:
        attempt = PaymentAttempt(payment=payment, razorpay_payment_id=result.id)
    elif _PROGRESS.index(result.status) <= _PROGRESS.index(attempt.status):
        return
    attempt.amount_paise = result.amount_paise
    attempt.currency = result.currency
    attempt.status = result.status
    attempt.method = result.method
    attempt.upi_id_masked = result.upi_id_masked
    attempt.error_code = result.error_code
    attempt.save()


def _apply(payment, result):
    """Pay the order if this result proves it. A paid payment never changes again."""
    if payment.status == Payment.Status.PAID:
        return
    if result.status == PaymentAttempt.Status.CAPTURED:
        expected = (to_paise(payment.amount), payment.currency)
        if (result.amount_paise, result.currency) == expected:
            _mark_paid(payment, result)
        else:
            logger.error('Order %s: captured money does not match the order', payment.order.code)
    elif result.status == PaymentAttempt.Status.FAILED:
        payment.status = Payment.Status.FAILED
        payment.save(update_fields=['status'])


def _mark_paid(payment, result):
    payment.status = Payment.Status.PAID
    payment.paid_at = timezone.now()
    payment.provider_ref = result.id
    payment.save(update_fields=['status', 'paid_at', 'provider_ref'])
    order = payment.order
    if order.status == Order.Status.CANCELLED:
        logger.error('Order %s was paid after it was cancelled: refund it', order.code)
    else:
        order.payment_due_at = None
        order.save(update_fields=['payment_due_at'])


@transaction.atomic
def release_unpaid_order(order_pk: int) -> bool:
    """Cancel an order whose time has passed and give its stock back. False if it must stay.

    Ask Razorpay first (`ask_razorpay`): this function only trusts what is recorded.
    """
    order = Order.objects.select_for_update().get(pk=order_pk)
    due_at = order.payment_due_at
    if due_at is None or timezone.now() < due_at + RELEASE_GRACE:
        return False
    if PaymentAttempt.objects.filter(
        payment__order=order, status=PaymentAttempt.Status.AUTHORIZED,
    ).exists():
        return False
    order.status = Order.Status.CANCELLED
    order.payment_due_at = None
    order.save(update_fields=['status', 'payment_due_at'])
    return_stock(order)
    Payment.objects.filter(order=order).update(status=Payment.Status.FAILED)
    return True
