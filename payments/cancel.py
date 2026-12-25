"""Cancelling an order together with its money, and changing how an unpaid one is paid."""

import logging
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction

from orders.cancellation import may_cancel
from orders.models import Order

from .gateway import GatewayError
from .ledger import PaymentRefused, ask_razorpay, cancel_locked_order
from .models import (
    Payment,
    PaymentAttempt,
    PaymentRefund,
    cash_amount_for,
    handling_fee_for,
    may_switch_to_cash,
)
from .paise import from_paise
from .payment_state import CancelRefundState, cancel_refund_state
from .refunds import reserve_what_is_owed, send_refunds

logger = logging.getLogger(__name__)


def cancel_order(order_pk: int, *, by: str, reason: str, note: str = '', staff=None) -> None:
    """Cancel once: stock back, refund on its way. A second call changes nothing.

    The refund is written down with the cancel and sent after it, so an order can never
    be cancelled with its refund forgotten. If Razorpay does not take it, the order stays
    cancelled and staff see it.
    """
    _look_for_a_payment(Order.objects.get(pk=order_pk))
    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_pk)
        if order.status == Order.Status.CANCELLED:
            return
        if not may_cancel(order.status, by):
            state = order.get_status_display().lower()
            raise PaymentRefused(f'This order is {state}, so it can no longer be cancelled.')
        cancel_locked_order(order, by=by, reason=reason, note=note, staff=staff)
        refunds = reserve_what_is_owed(order, after_failure=True, staff=staff)
    send_refunds(refunds)


def _look_for_a_payment(order: Order) -> None:
    """Learn of a payment made a moment ago. Without an answer it is found and sent back later."""
    started = Payment.objects.filter(order=order, razorpay_order_id__isnull=False).first()
    if started is None or order.payment_due_at is None:
        return
    try:
        ask_razorpay(started)
    except GatewayError as exc:
        logger.warning('Order %s changes without an answer from Razorpay. %s', order.code, exc)


def switch_to_cash(order: Order) -> None:
    """Let an unpaid online order be paid in cash. Online money that comes later goes back."""
    _look_for_a_payment(order)
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if locked.payment_method == Order.PaymentMethod.COD:
            return
        if Payment.objects.filter(order=locked, status=Payment.Status.PAID).exists():
            raise PaymentRefused('This order is already paid.')
        if not may_switch_to_cash(locked):
            raise PaymentRefused('This order can no longer be changed to cash on delivery.')
        locked.payment_method = Order.PaymentMethod.COD
        locked.payment_due_at = None
        locked.save(update_fields=['payment_method', 'payment_due_at'])
        Payment.objects.update_or_create(order=locked, defaults={
            'provider': Payment.Provider.COD, 'status': Payment.Status.PENDING,
            'handling_fee': handling_fee_for(locked), 'amount': cash_amount_for(locked),
        })


@dataclass(frozen=True)
class OrderMoney:
    """The online money of one order, in paise."""

    received: int     # captured by us, or still held by the bank
    captured: int
    reserved: int     # refunds we wrote down that did not fail
    on_its_way: int
    sent_back: int

    @classmethod
    def of(cls, order: Order) -> 'OrderMoney':
        """Reads prefetched rows, so a list of orders stays a few queries."""
        payment = getattr(order, 'payment', None)
        attempts = list(payment.attempts.all()) if payment else []
        captured = [a for a in attempts if a.status == PaymentAttempt.Status.CAPTURED]
        held = [a for a in attempts if a.status == PaymentAttempt.Status.AUTHORIZED]
        refunds = [refund for attempt in captured for refund in attempt.refunds.all()]

        def total(*statuses):
            return sum(r.amount_paise for r in refunds if r.status in statuses)

        captured_paise = sum(a.amount_paise for a in captured)
        status = PaymentRefund.Status
        return cls(
            received=captured_paise + sum(a.amount_paise for a in held),
            captured=captured_paise,
            reserved=total(status.REQUESTED, status.PENDING, status.PROCESSED),
            on_its_way=total(status.PENDING),
            sent_back=total(status.PROCESSED),
        )

    @property
    def refund_state(self) -> CancelRefundState:
        return cancel_refund_state(
            received_paise=self.received, on_its_way_paise=self.on_its_way,
            sent_back_paise=self.sent_back,
        )

    @property
    def still_to_refund(self) -> Decimal:
        """What a cancel now would send back."""
        return from_paise(self.received - self.reserved)

    @property
    def not_taken_on(self) -> Decimal:
        """What Razorpay holds for a cancelled order and has not agreed to send back."""
        return from_paise(self.captured - self.on_its_way - self.sent_back)
