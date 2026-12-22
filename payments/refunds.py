"""Refunds asked for by staff: reserve the amount under a lock, then ask Razorpay.

The row is stored before Razorpay is called and counts against what is left, so two
refunds at once can never return more than was paid. A request repeated with its key
continues the same refund.
"""

import logging
from decimal import Decimal

from django.db import transaction

from orders.models import Order

from . import gateway
from .ledger import PaymentRefused, ask_razorpay_about_refunds, record_refund
from .models import PaymentAttempt, PaymentRefund
from .paise import from_paise, to_paise

logger = logging.getLogger(__name__)


def refund_order(
    order: Order, *, key: str, amount: Decimal | None, reason: str, requested_by,
) -> tuple[PaymentRefund, bool]:
    """Refund part of an order, or all that is left. Returns the refund and whether it is new."""
    refund, is_new = _reserve(order, key, amount, reason, requested_by)
    if refund.status == PaymentRefund.Status.REQUESTED:
        _send(refund)
        refund.refresh_from_db()
    if refund.status == PaymentRefund.Status.FAILED:
        raise PaymentRefused('Razorpay did not make this refund. Try again with a new request key.')
    return refund, is_new


def _send(refund):
    try:
        result = gateway.refund(
            razorpay_payment_id=refund.attempt.razorpay_payment_id,
            amount_paise=refund.amount_paise, key=refund.idempotency_key,
        )
    except gateway.GatewayRejected as exc:
        logger.error('Refund %s: %s', refund.pk, exc)
        # An earlier try whose answer was lost may have worked: only Razorpay's list can tell.
        ask_razorpay_about_refunds(refund.attempt)
        PaymentRefund.objects.filter(
            pk=refund.pk, status=PaymentRefund.Status.REQUESTED,
        ).update(status=PaymentRefund.Status.FAILED)
    else:
        record_refund(result)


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
    """Money we should not keep goes back first; then the payment that paid the order."""
    of_order = PaymentAttempt.objects.filter(payment__order=order)
    captured = of_order.filter(status=PaymentAttempt.Status.CAPTURED)
    return of_order.to_give_back().first() or captured.first()
