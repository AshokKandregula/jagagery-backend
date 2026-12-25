"""What each Razorpay webhook event does."""

import logging

from django.db import transaction

from .gateway import GatewayPayment, GatewayRefund, MalformedEntity
from .ledger import record_payments, record_refund
from .models import Payment, PaymentAttempt, RazorpayEvent
from .refunds import give_back_late_money

logger = logging.getLogger(__name__)

DUPLICATE = 'DUPLICATE'

_PAYMENT_EVENTS = {'order.paid', 'payment.authorized', 'payment.captured', 'payment.failed'}
_REFUND_EVENTS = {
    'refund.created', 'refund.processed', 'refund.failed', 'refund.speed_changed',
}


@transaction.atomic
def handle_event(event_id: str, body: dict) -> str:
    """Handle one signed delivery and return its outcome.

    The event is remembered in the same transaction as its effect: if anything fails,
    nothing is stored and Razorpay's next delivery is not mistaken for a duplicate.
    """
    event, is_new = RazorpayEvent.objects.get_or_create(event_id=event_id, defaults={
        'event_type': body.get('event', ''), 'outcome': RazorpayEvent.Outcome.IGNORED,
    })
    if not is_new:
        return DUPLICATE
    if event.event_type in _PAYMENT_EVENTS | _REFUND_EVENTS and _record(event.event_type, body):
        event.outcome = RazorpayEvent.Outcome.PROCESSED
        event.save(update_fields=['outcome'])
    return event.outcome


def give_back_money_of(body: dict) -> None:
    """Refund the event's payment if its order is cancelled or now paid in cash.

    Call it after `handle_event`: Razorpay is never asked inside a transaction.
    """
    razorpay_order_id = GatewayPayment.from_entity(_entity(body, 'payment')).razorpay_order_id
    give_back_late_money(Payment.objects.get(razorpay_order_id=razorpay_order_id).order_id)


def _record(event_type, body):
    """Write the event to the ledger; False if the payment is not one of ours."""
    result = GatewayPayment.from_entity(_entity(body, 'payment'))
    payment = Payment.objects.filter(razorpay_order_id=result.razorpay_order_id).first()
    if payment is None:
        if result.status == PaymentAttempt.Status.CAPTURED:
            logger.warning('Razorpay captured money for an order we do not know')
        return False
    record_payments(payment.pk, [result])
    if event_type in _REFUND_EVENTS:
        record_refund(GatewayRefund.from_entity(_entity(body, 'refund')))
    return True


def _entity(body, name):
    try:
        return body['payload'][name]['entity']
    except (KeyError, TypeError) as exc:
        raise MalformedEntity(f'The event has no {name}.') from exc
