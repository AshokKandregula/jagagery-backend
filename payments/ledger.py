"""How an online payment is started, proven and recorded.

Every result, from the checkout window, a webhook, a repeated start or the
reconcile_payments command, goes through `record_payments`. Razorpay is never called
inside a transaction. Locks are taken in one order: order, payment, stock.
"""

import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from orders.cancellation import may_cancel, record_cancellation
from orders.models import Cancellation, Order

from . import gateway
from .models import Payment, PaymentAttempt, PaymentRefund, may_be_paid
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
]

# What Razorpay took on. One that failed or has no answer yet is an alert for staff.
REAL_REFUNDS = [PaymentRefund.Status.PENDING, PaymentRefund.Status.PROCESSED]

_OPEN_REFUND = {PaymentRefund.Status.REQUESTED, PaymentRefund.Status.PENDING}


class PaymentRefused(Exception):
    """A request we will not carry out. The message is fit to show to the person asking."""


def start_online_payment(order: Order) -> Payment:
    """Give the order a Razorpay order to pay, or find out that it is already paid."""
    payment = Payment.objects.select_related('order').filter(order=order).first()
    if payment and payment.razorpay_order_id and payment.status != Payment.Status.PAID:
        payment = ask_razorpay(payment)
    # Paid, or the bank already holds the money: never send this customer to order again.
    if payment and (payment.status == Payment.Status.PAID or payment.has_authorized_attempt):
        return payment
    if payment is None or payment.razorpay_order_id is None:
        _refuse_unless_payable(order)
        if order.total == 0:
            return _settle_free_order(order)
        try:
            razorpay_order_id = gateway.create_order(
                amount_paise=to_paise(order.total),
                currency=settings.RAZORPAY_CURRENCY,
                receipt=order.code,
            )
        except gateway.GatewayRejected as exc:
            logger.error('Order %s: no Razorpay order. %s', order.code, exc)
            raise PaymentRefused(
                'Online payment did not work for this order. '
                'You can place it again with cash on delivery.',
            ) from exc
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


def _settle_free_order(order):
    """A coupon took off everything: there is nothing to pay and nothing to ask Razorpay."""
    payment, _ = Payment.objects.get_or_create(order=order, defaults={
        'provider': Payment.Provider.RAZORPAY, 'amount': order.total,
        'status': Payment.Status.PAID, 'paid_at': timezone.now(),
    })
    return payment


@transaction.atomic
def _attach_razorpay_order(order, razorpay_order_id):
    """Keep the first Razorpay order; one opened by a request that came second is never used."""
    locked = Order.objects.select_for_update().get(pk=order.pk)
    if locked.payment_method == Order.PaymentMethod.COD:
        raise PaymentRefused('This order is paid in cash on delivery now.')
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
    # Proof of another payment is still recorded: money paid twice must be given back.
    if payment.status == Payment.Status.PAID and payment.provider_ref == razorpay_payment_id:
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
    """Record everything Razorpay knows about this payment, refunds included."""
    results = gateway.fetch_order_payments(payment.razorpay_order_id)
    refunds = [
        refund
        for result in results if result.refunded_paise
        for refund in gateway.fetch_refunds(result.id)
    ]
    with transaction.atomic():
        recorded = record_payments(payment.pk, results)
        for refund in refunds:
            record_refund(refund)
    return recorded


@transaction.atomic
def record_payments(payment_pk: int, results: list[gateway.GatewayPayment]) -> Payment:
    """Write what Razorpay reported. Safe to repeat, and in any order."""
    order = Order.objects.select_for_update().get(payment=payment_pk)
    payment = Payment.objects.select_for_update().get(pk=payment_pk)
    payment.order = order
    for result in results:
        if result.razorpay_order_id != payment.razorpay_order_id:
            raise PaymentRefused('This payment belongs to another order.')
        attempt = _record_attempt(payment, result)
        # Money that still arrives for an order now paid in cash never pays it: it goes back.
        is_cash = payment.provider == Payment.Provider.COD
        if payment.status != Payment.Status.PAID and not is_cash:
            _apply(payment, attempt, is_refunded=result.refunded_paise > 0)
    return payment


def _record_attempt(payment, result):
    """Return the stored attempt, moved forward if this result is news."""
    attempt = PaymentAttempt.objects.filter(razorpay_payment_id=result.id).first()
    if attempt is None:
        attempt = PaymentAttempt(payment=payment, razorpay_payment_id=result.id)
    elif _PROGRESS.index(result.status) <= _PROGRESS.index(attempt.status):
        return attempt
    attempt.amount_paise = result.amount_paise
    attempt.currency = result.currency
    attempt.status = result.status
    attempt.method = result.method
    attempt.upi_id_masked = result.upi_id_masked
    attempt.error_code = result.error_code
    attempt.save()
    return attempt


def _apply(payment, attempt, *, is_refunded):
    """Pay the order if the stored attempt proves it. Never decide from the event itself:
    it may be older than what we know."""
    if attempt.status == PaymentAttempt.Status.CAPTURED:
        held = (attempt.refundable_paise, attempt.currency)
        if not is_refunded and held == (to_paise(payment.amount), payment.currency):
            _mark_paid(payment, attempt)
        else:
            logger.error('Order %s: captured money does not match the order', payment.order.code)
    elif payment.has_authorized_attempt:
        payment.status = Payment.Status.PENDING
        payment.save(update_fields=['status'])
    elif attempt.status == PaymentAttempt.Status.FAILED:
        payment.status = Payment.Status.FAILED
        payment.save(update_fields=['status'])


def _mark_paid(payment, attempt):
    payment.status = Payment.Status.PAID
    payment.paid_at = timezone.now()
    payment.provider_ref = attempt.razorpay_payment_id
    payment.save(update_fields=['status', 'paid_at', 'provider_ref'])
    order = payment.order
    if order.status == Order.Status.CANCELLED:
        logger.error('Order %s was paid after it was cancelled', order.code)
    else:
        order.payment_due_at = None
        order.save(update_fields=['payment_due_at'])


def cancel_locked_order(order: Order, **who_and_why) -> None:
    """Every cancel ends here. Call it while the order's row is locked."""
    record_cancellation(order, **who_and_why)
    Payment.objects.filter(order=order, provider=Payment.Provider.RAZORPAY).exclude(
        status=Payment.Status.PAID,
    ).update(status=Payment.Status.FAILED)


@transaction.atomic
def release_unpaid_order(order_pk: int) -> bool:
    """Cancel an order whose time has passed and give its stock back. False if it must stay.

    Ask Razorpay first (`ask_razorpay`): this function only trusts what is recorded.
    """
    order = Order.objects.select_for_update().get(pk=order_pk)
    due_at = order.payment_due_at
    if due_at is None or timezone.now() < due_at + RELEASE_GRACE:
        return False
    payment = Payment.objects.filter(order=order).first()
    if payment is not None and payment.has_authorized_attempt:
        return False
    cancel_locked_order(
        order, by=Cancellation.By.SHOP, reason=Cancellation.Reason.NOT_PAID,
    )
    return True


@transaction.atomic
def record_refund(result: gateway.GatewayRefund) -> None:
    """Write what Razorpay reported about a refund: ours, or one made in its dashboard.

    An order whose whole payment went back is cancelled, unless it was already shipped.
    """
    # The order first, as everywhere: this may cancel it.
    order = Order.objects.select_for_update().get(
        payment__attempts__razorpay_payment_id=result.razorpay_payment_id,
    )
    attempt = PaymentAttempt.objects.select_for_update().get(
        razorpay_payment_id=result.razorpay_payment_id,
    )
    refund = (
        attempt.refunds.filter(razorpay_refund_id=result.id).first()
        or attempt.refunds.filter(idempotency_key=result.receipt).first()
    )
    if refund is None:
        refund = attempt.refunds.create(
            # A staff key cannot contain a colon, so this can never clash with one.
            idempotency_key=f'razorpay:{result.id}', razorpay_refund_id=result.id,
            amount_paise=result.amount_paise, status=result.status,
        )
    # A finished refund stays as it is. Without Razorpay's id, FAILED was only our own guess.
    elif refund.status in _OPEN_REFUND or refund.razorpay_refund_id is None:
        refund.razorpay_refund_id = result.id
        refund.status = result.status
        refund.save(update_fields=['razorpay_refund_id', 'status', 'updated_at'])
    if _was_the_whole_price(attempt):
        _go_on_without(attempt, order, refund)


def _was_the_whole_price(attempt):
    """True if this attempt paid its order and Razorpay took on refunding all of it."""
    payment = attempt.payment
    refunds = attempt.refunds.filter(status__in=REAL_REFUNDS)
    refunded_paise = refunds.aggregate(sum=Sum('amount_paise'))['sum'] or 0
    return (
        payment.status == Payment.Status.PAID
        and payment.provider_ref == attempt.razorpay_payment_id
        and refunded_paise >= attempt.amount_paise
    )


def _go_on_without(attempt, order, refund):
    """The payment of this order went back. If that was done at Razorpay and we still hold a
    second one, that one pays the order now. Otherwise the order is cancelled, unless it was
    already shipped: staff who refund the paying payment mean the order itself."""
    payment = attempt.payment
    captured = payment.attempts.filter(status=PaymentAttempt.Status.CAPTURED)
    price = to_paise(payment.amount)
    other = next((one for one in captured if one.refundable_paise == price), None)
    # Decided from every refund that sent it back, not from the one that was reported last.
    is_all_from_staff = not attempt.refunds.filter(
        status__in=REAL_REFUNDS, requested_by=None,
    ).exists()
    if other is not None and not is_all_from_staff:
        payment.provider_ref = other.razorpay_payment_id
        payment.taken_over_at = timezone.now()
        payment.save(update_fields=['provider_ref', 'taken_over_at'])
    elif may_cancel(order.status, Cancellation.By.SHOP):
        staff = refund.requested_by
        cancel_locked_order(
            order, by=Cancellation.By.MILL if staff else Cancellation.By.SHOP,
            reason=Cancellation.Reason.REFUNDED, note=refund.reason, staff=staff,
        )


def ask_razorpay_about_refunds(attempt: PaymentAttempt) -> None:
    """Record every refund Razorpay knows for this payment."""
    for result in gateway.fetch_refunds(attempt.razorpay_payment_id):
        record_refund(result)
