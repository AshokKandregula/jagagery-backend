"""Is an order paid, in words fit for the customer? Pure rules, no database."""

from decimal import Decimal

from django.db.models import TextChoices


class PaymentState(TextChoices):
    PAID = 'PAID', 'Paid'
    CHECKING_PAYMENT = 'CHECKING_PAYMENT', 'Your payment is being checked'
    AWAITING_PAYMENT = 'AWAITING_PAYMENT', 'Not paid yet'
    PAYMENT_EXPIRED = 'PAYMENT_EXPIRED', 'The time to pay has passed'
    DUE_ON_DELIVERY = 'DUE_ON_DELIVERY', 'To pay in cash on delivery'
    PAID_ON_DELIVERY = 'PAID_ON_DELIVERY', 'Paid in cash on delivery'
    NOT_PAID = 'NOT_PAID', 'Not paid'


class RefundState(TextChoices):
    ON_ITS_WAY = 'ON_ITS_WAY', 'On its way'
    SENT_BACK = 'SENT_BACK', 'Sent back'


class CancelRefundState(TextChoices):
    """Where the money of a cancelled order is."""

    NOTHING_TO_REFUND = 'NOTHING_TO_REFUND', 'Nothing to refund'
    BEING_ARRANGED = 'BEING_ARRANGED', 'Being arranged'
    ON_ITS_WAY = 'ON_ITS_WAY', 'On its way'
    SENT_BACK = 'SENT_BACK', 'Sent back'


def cancel_refund_state(
    *, received_paise: int, on_its_way_paise: int, sent_back_paise: int,
) -> CancelRefundState:
    if received_paise == 0:
        return CancelRefundState.NOTHING_TO_REFUND
    if sent_back_paise >= received_paise:
        return CancelRefundState.SENT_BACK
    if sent_back_paise + on_its_way_paise >= received_paise:
        return CancelRefundState.ON_ITS_WAY
    return CancelRefundState.BEING_ARRANGED


def payment_state(
    *, amount: Decimal, is_paid: bool, is_cash: bool, holds_money: bool,
    is_unpaid_online: bool, may_be_paid: bool, is_cancelled: bool, is_delivered: bool,
) -> PaymentState:
    if is_paid or amount == 0:
        return PaymentState.PAID
    # The bank holds the money, or it arrived and does not match: never ask to pay again.
    if holds_money:
        return PaymentState.CHECKING_PAYMENT
    if is_unpaid_online:
        return PaymentState.AWAITING_PAYMENT if may_be_paid else PaymentState.PAYMENT_EXPIRED
    if not is_cash or is_cancelled:
        return PaymentState.NOT_PAID
    # The courier hands over the parcel against the cash; nothing records the cash itself.
    return PaymentState.PAID_ON_DELIVERY if is_delivered else PaymentState.DUE_ON_DELIVERY
