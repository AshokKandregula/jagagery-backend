"""Cancelling an order: who may do it until when, and the one place where it happens."""

from .models import Cancellation, Order
from .stock import return_stock

By = Cancellation.By
Reason = Cancellation.Reason

CUSTOMER_REASONS = [
    Reason.CHANGED_MIND, Reason.ORDERED_BY_MISTAKE, Reason.WRONG_DETAILS, Reason.TOO_SLOW,
    Reason.OTHER,
]
MILL_REASONS = [
    Reason.CUSTOMER_ASKED, Reason.OUT_OF_STOCK, Reason.CANNOT_DELIVER, Reason.OTHER,
]

_UNTIL_SHIPPED = {Order.Status.PENDING, Order.Status.PACKED}
_MAY_CANCEL = {
    By.CUSTOMER: {Order.Status.PENDING},
    By.MILL: _UNTIL_SHIPPED,
    By.SHOP: _UNTIL_SHIPPED,
}


def may_cancel(status: str, by: str) -> bool:
    return status in _MAY_CANCEL[by]


def cancelled_text(cancellation: Cancellation | None) -> str:
    """Who cancelled, in words for the customer. The mill's own reason is not in them."""
    if cancellation is None:
        return 'Cancelled'
    if cancellation.reason == Reason.NOT_PAID:
        return 'Cancelled because it was not paid in time'
    if cancellation.reason == Reason.REFUNDED:
        return 'Cancelled because it was refunded in full'
    return 'Cancelled by you' if cancellation.cancelled_by == By.CUSTOMER else 'Cancelled by the mill'


def record_cancellation(order: Order, *, by: str, reason: str, note: str = '', staff=None) -> None:
    """Cancel the order and give its stock back. Call it while the order's row is locked.

    The caller has checked that the order may be cancelled; a second record is refused
    by the database.
    """
    Cancellation.objects.create(
        order=order, cancelled_by=by, reason=reason, note=note, staff=staff,
    )
    order.status = Order.Status.CANCELLED
    order.payment_due_at = None
    order.save(update_fields=['status', 'payment_due_at'])
    return_stock(order)
