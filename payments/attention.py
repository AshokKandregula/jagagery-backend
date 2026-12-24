"""Payments that need a person: shown on the staff dashboard and by reconcile_payments."""

from datetime import timedelta

from django.utils import timezone

from orders.models import Order

from .models import Payment, PaymentAttempt, PaymentRefund
from .paise import from_paise
from .refund_debt import unreturned_paise

# reconcile_payments releases an unpaid order within minutes. Later than this, it is not running.
OVERDUE = timedelta(hours=1)


def payments_needing_attention() -> list[tuple[Order, str]]:
    """Each order with what is wrong and what to do about it."""
    now = timezone.now()
    owed = PaymentAttempt.objects.to_give_back().select_related('payment__order')
    found = [(attempt.payment.order, _what_is_owed(attempt)) for attempt in owed]
    refunds = PaymentRefund.objects.select_related('attempt__payment__order')
    found += [
        (refund.attempt.payment.order,
         f'has a refund of ₹{refund.amount} that Razorpay has not confirmed: '
         f'send it again with the key {refund.idempotency_key}')
        for refund in refunds.filter(status=PaymentRefund.Status.REQUESTED)
    ]
    found += [
        (attempt.payment.order,
         f'had a refund fail: ₹{from_paise(missing)} has not gone back to the customer')
        for attempt, missing in _failed_refunds()
    ]
    waiting = PaymentAttempt.objects.filter(
        status=PaymentAttempt.Status.AUTHORIZED,
    ).exclude(payment__status=Payment.Status.PAID).select_related('payment__order')
    found += [
        (attempt.payment.order,
         'has a payment that was authorised but not captured: capture or void it at Razorpay')
        for attempt in waiting
    ]
    found += [
        (order, 'is unpaid, past its time and still holds stock: '
                'reconcile_payments is not running, or its log says why it cannot')
        for order in Order.objects.filter(payment_due_at__lt=now - OVERDUE)
        if order not in {attempt.payment.order for attempt in waiting}
    ]
    return found


def _what_is_owed(attempt):
    amount = from_paise(attempt.owed_paise)
    paid_the_order = attempt.razorpay_payment_id == attempt.payment.provider_ref
    if paid_the_order and attempt.refunds.filter(status=PaymentRefund.Status.FAILED).exists():
        return f'had a refund fail: ₹{amount} has not gone back to the customer'
    return f'needs a refund of ₹{amount}'


def _failed_refunds():
    """Payments with failed refunds that later ones do not make up for, and by how much.

    Money listed by to_give_back is left out: one debt is reported once. So are cancelled
    orders: to_give_back knows exactly what they owe.
    """
    attempts = PaymentAttempt.objects.filter(refunds__status=PaymentRefund.Status.FAILED).exclude(
        pk__in=PaymentAttempt.objects.to_give_back().values('pk'),
    ).exclude(payment__order__status=Order.Status.CANCELLED)
    for attempt in attempts.select_related('payment__order').distinct():
        missing = unreturned_paise([
            (
                refund.amount_paise, refund.created_at,
                refund.updated_at if refund.status == PaymentRefund.Status.FAILED else None,
            )
            for refund in attempt.refunds.all()
        ])
        if missing > 0:
            yield attempt, missing
