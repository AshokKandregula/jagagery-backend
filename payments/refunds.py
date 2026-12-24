"""Refunds: reserve the amount under a lock, then ask Razorpay.

Staff ask for one with `refund_order`. Money that is not ours to keep, of a cancelled
order or of one switched to cash on delivery, goes back with `give_back`.

The row is stored before Razorpay is called and counts against what is left, so two
refunds at once can never return more than was paid. A request repeated with its key
continues the same refund.
"""

import logging
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from orders.models import Order

from . import gateway
from .ledger import PaymentRefused, ask_razorpay_about_refunds, record_refund
from .models import PaymentAttempt, PaymentRefund
from .paise import from_paise, to_paise

logger = logging.getLogger(__name__)

# Razorpay lists a refund at once. One it still does not know after this was never made.
LOST_AFTER = timedelta(days=1)
# Longer than one call can take, so two tries of one refund are never under way together.
ONE_TRY = timedelta(seconds=30)


def refund_order(
    order: Order, *, key: str, amount: Decimal | None, reason: str, requested_by,
) -> tuple[PaymentRefund, bool]:
    """Refund part of an order, or all that is left. Returns the refund and whether it is new."""
    refund, is_new = _reserve(order, key, amount, reason, requested_by)
    if refund.status == PaymentRefund.Status.REQUESTED:
        _send(refund, is_new)
        refund.refresh_from_db()
    if refund.status == PaymentRefund.Status.FAILED:
        raise PaymentRefused('Razorpay did not make this refund. Try again with a new request key.')
    return refund, is_new


def _send(refund, is_new):
    try:
        result = gateway.refund(
            razorpay_payment_id=refund.attempt.razorpay_payment_id,
            amount_paise=refund.amount_paise, key=refund.idempotency_key,
        )
    except gateway.GatewayRejected as exc:
        logger.error('Refund %s: %s', refund.pk, exc)
        # An earlier try whose answer was lost may have worked: only Razorpay's list can tell.
        ask_razorpay_about_refunds(refund.attempt)
        refund.refresh_from_db()
        if refund.status == PaymentRefund.Status.REQUESTED:
            if not is_new and timezone.now() < refund.created_at + LOST_AFTER:
                # The first try may still be under way, so its amount stays reserved.
                raise gateway.GatewayUnavailable('An earlier try is not settled') from exc
            _give_up(PaymentRefund.objects.filter(pk=refund.pk))
    else:
        record_refund(result)


def _give_up(refunds):
    refunds.filter(status=PaymentRefund.Status.REQUESTED).update(
        status=PaymentRefund.Status.FAILED, updated_at=timezone.now(),
    )


def follow_up_refunds(attempt: PaymentAttempt) -> None:
    """Learn how this payment's open refunds ended, and close those Razorpay never made."""
    ask_razorpay_about_refunds(attempt)
    if orders_that_give_back_by_themselves().filter(payment=attempt.payment_id).exists():
        return   # reconcile_payments keeps sending those until Razorpay answers
    _give_up(attempt.refunds.filter(created_at__lt=timezone.now() - LOST_AFTER))


def reserve_what_is_owed(order: Order, *, after_failure: bool, staff=None) -> list[PaymentRefund]:
    """Write a refund for all money of this order that is not ours to keep.

    Call it while the order's row is locked, and `send_refunds` after the commit.
    `after_failure` also tries again what Razorpay refused before.
    """
    owed = PaymentAttempt.objects.filter(payment__order=order).to_give_back()
    if not after_failure:
        owed = owed.without_a_failed_refund()
    return [
        attempt.refunds.create(
            idempotency_key=f'cancel-{uuid4().hex}', amount_paise=attempt.owed_paise,
            reason='Money of a cancelled order or a changed payment method', requested_by=staff,
        )
        for attempt in owed
    ]


def send_refunds(refunds: list[PaymentRefund]) -> bool:
    """Ask Razorpay for each new refund. False if one got no answer: it stays on record."""
    return all([_try(_send, refund, True) for refund in refunds])


def _send_again(refund):
    """A try whose answer was lost may have worked: look first, then use the same key."""
    ask_razorpay_about_refunds(refund.attempt)
    refund.refresh_from_db()
    if refund.status == PaymentRefund.Status.REQUESTED:
        _send(refund, False)


def _try(send, refund, *args) -> bool:
    try:
        send(refund, *args)
    except gateway.GatewayError as exc:
        logger.error('Refund %s is not settled. %s', refund.pk, exc)
        return False
    return True


def is_not_ours_to_keep(order: Order) -> bool:
    """Online money of a cancelled order, or of one now paid in cash, goes back."""
    is_cash = order.payment_method == Order.PaymentMethod.COD
    return is_cash or order.status == Order.Status.CANCELLED


def give_back(order_pk: int, *, after_failure: bool = False, staff=None) -> bool:
    """Send back what this order still owes, and repeat refunds that got no answer.

    Only for a cancelled order or one now paid in cash; for any other it does nothing.
    False if Razorpay did not answer.
    """
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_pk)
        if not is_not_ours_to_keep(order):
            return True
        unanswered = list(PaymentRefund.objects.select_related('attempt').filter(
            attempt__payment__order=order, status=PaymentRefund.Status.REQUESTED,
            updated_at__lt=timezone.now() - ONE_TRY,
        ))
        for refund in unanswered:
            refund.save(update_fields=['updated_at'])
        reserved = reserve_what_is_owed(order, after_failure=after_failure, staff=staff)
    are_repeated = all([_try(_send_again, refund) for refund in unanswered])
    return send_refunds(reserved) and are_repeated


def orders_that_give_back_by_themselves():
    """Orders whose late money is refunded without a person.

    Not those cancelled before cancels were recorded: staff may have paid them back by hand.
    """
    return Order.objects.filter(
        Q(cancellation__isnull=False) | Q(payment_method=Order.PaymentMethod.COD),
    )


def give_back_late_money(order_pk: int) -> None:
    """Call it after an online payment was recorded, outside its transaction."""
    if orders_that_give_back_by_themselves().filter(pk=order_pk).exists():
        give_back(order_pk)


@transaction.atomic
def _reserve(order, key, amount, reason, requested_by):
    Order.objects.select_for_update().get(pk=order.pk)
    existing = PaymentRefund.objects.select_related('attempt').filter(idempotency_key=key).first()
    if existing is not None:
        same_order = existing.attempt.payment.order_id == order.pk
        if not same_order or (amount is not None and existing.amount != amount):
            raise PaymentRefused('This request key was used for another refund.')
        if existing.status == PaymentRefund.Status.REQUESTED:
            if timezone.now() < existing.updated_at + ONE_TRY:
                raise gateway.GatewayUnavailable('This refund is being sent right now')
            existing.save(update_fields=['updated_at'])
        return existing, False

    attempt = next_to_refund(order)
    if amount is None and attempt and paid_the_order(attempt) and _was_paid_twice(order):
        raise PaymentRefused(
            'The extra payment of this order was already given back. '
            'To refund the order itself, give the amount.',
        )
    left = attempt.refundable_paise if attempt else 0
    amount_paise = left if amount is None else to_paise(amount)
    if left == 0:
        raise PaymentRefused('This order has no online payment left to refund.')
    if amount_paise > left:
        raise PaymentRefused(f'At most ₹{from_paise(left)} can be refunded.')
    refund = PaymentRefund.objects.create(
        attempt=attempt, idempotency_key=key, amount_paise=amount_paise,
        reason=reason, requested_by=requested_by,
    )
    return refund, True


def paid_the_order(attempt: PaymentAttempt) -> bool:
    return attempt.razorpay_payment_id == attempt.payment.provider_ref


def _was_paid_twice(order):
    captured = PaymentAttempt.objects.filter(
        payment__order=order, status=PaymentAttempt.Status.CAPTURED,
    )
    return order.status != Order.Status.CANCELLED and captured.count() > 1


def next_to_refund(order: Order) -> PaymentAttempt | None:
    """The payment a refund would come from. Money we should not keep goes back first; then the payment that paid the order."""
    of_order = PaymentAttempt.objects.filter(payment__order=order)
    that_paid = of_order.filter(razorpay_payment_id=F('payment__provider_ref'))
    return of_order.to_give_back().first() or that_paid.first()
