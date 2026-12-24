"""Is an order paid, in words fit for the customer? Pure rules, no database."""

from decimal import Decimal

from django.db.models import TextChoices


class PaymentState(TextChoices):
    PAID = 'PAID', 'Paid'
    AWAITING_PAYMENT = 'AWAITING_PAYMENT', 'Not paid yet'
    DUE_ON_DELIVERY = 'DUE_ON_DELIVERY', 'To pay in cash on delivery'
    PAID_ON_DELIVERY = 'PAID_ON_DELIVERY', 'Paid in cash on delivery'
    NOT_PAID = 'NOT_PAID', 'Not paid'


class RefundState(TextChoices):
    ON_ITS_WAY = 'ON_ITS_WAY', 'On its way'
    SENT_BACK = 'SENT_BACK', 'Sent back'


def payment_state(
    *, is_paid: bool, is_cash: bool, order_status: str, is_awaiting_payment: bool, amount: Decimal,
) -> PaymentState:
    if is_paid or amount == 0:
        return PaymentState.PAID
    if is_awaiting_payment:
        return PaymentState.AWAITING_PAYMENT
    if not is_cash or order_status == 'CANCELLED':
        return PaymentState.NOT_PAID
    # The courier hands over the parcel against the cash; nothing records the cash itself.
    if order_status == 'DELIVERED':
        return PaymentState.PAID_ON_DELIVERY
    return PaymentState.DUE_ON_DELIVERY
