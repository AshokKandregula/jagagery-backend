"""Refunds: reserve the amount under a lock, ask Razorpay, then write the answer.

The row is stored before Razorpay is called and counts against what is left, so two
refunds at once can never return more than was paid. A request repeated with its key
continues the same refund.
"""

from decimal import Decimal

from django.db import transaction

from orders.models import Order

from . import gateway
from .ledger import PaymentRefused
from .models import Payment, PaymentAttempt, PaymentRefund
from .paise import from_paise, to_paise

_OPEN = {PaymentRefund.Status.REQUESTED, PaymentRefund.Status.PENDING}


def refund_order(
    order: Order, *, key: str, amount: Decimal | None, reason: str, requested_by,
) -> tuple[PaymentRefund, bool]:
    """Refund part of an order, or all that is left. Returns the refund and whether it is new."""
    refund, is_new = _reserve(order, key, amount, reason, requested_by)
    if refund.status != PaymentRefund.Status.REQUESTED:
        return refund, is_new
    try:
        result = gateway.refund(
            razorpay_payment_id=refund.attempt.razorpay_payment_id,
            amount_paise=refund.amount_paise, key=key,
        )
    except gateway.GatewayRejected as exc:
        PaymentRefund.objects.filter(
            pk=refund.pk, status=PaymentRefund.Status.REQUESTED,
        ).update(status=PaymentRefund.Status.FAILED)
        raise PaymentRefused('Razorpay refused this refund. Look at its dashboard.') from exc
    return _write_result(refund.pk, result), is_new


@transaction.atomic
def _reserve(order, key, amount, reason, requested_by):
    Order.objects.select_for_update().get(pk=order.pk)
    existing = PaymentRefund.objects.select_related('attempt').filter(idempotency_key=key).first()
    if existing is not None:
        same_order = existing.attempt.payment.order_id == order.pk
        if not same_order or (amount is not None and existing.amount != amount):
            raise PaymentRefused('This request key was used for another refund.')
        return existing, False

    attempt = _attempt_to_refund(order)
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


def _attempt_to_refund(order):
    """The payment that paid the order first; then any other money captured for it."""
    captured = PaymentAttempt.objects.select_related('payment').filter(
        payment__order=order, status=PaymentAttempt.Status.CAPTURED,
    )
    with_money = [attempt for attempt in captured if attempt.refundable_paise > 0]
    return min(
        with_money,
        key=lambda attempt: attempt.razorpay_payment_id != attempt.payment.provider_ref,
        default=None,
    )


@transaction.atomic
def _write_result(refund_pk, result):
    refund = PaymentRefund.objects.select_for_update().get(pk=refund_pk)
    # Until Razorpay gave it an id, a FAILED here is only our own guess.
    if refund.status in _OPEN or refund.razorpay_refund_id is None:
        refund.razorpay_refund_id = result.id
        refund.status = result.status
        refund.save(update_fields=['razorpay_refund_id', 'status', 'updated_at'])
    return refund


def record_refund(payment: Payment, result: gateway.GatewayRefund) -> None:
    """Record a refund a webhook told us about, ours or one made in Razorpay's dashboard."""
    refund = (
        PaymentRefund.objects.filter(razorpay_refund_id=result.id).first()
        or PaymentRefund.objects.filter(
            idempotency_key=result.receipt, attempt__payment=payment,
        ).first()
    )
    if refund is None:
        refund = PaymentRefund.objects.create(
            attempt=payment.attempts.get(razorpay_payment_id=result.razorpay_payment_id),
            # A staff key cannot contain a colon, so this can never clash with one.
            idempotency_key=f'razorpay:{result.id}',
            amount_paise=result.amount_paise,
        )
    _write_result(refund.pk, result)
