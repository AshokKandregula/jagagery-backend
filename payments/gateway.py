"""The only module that talks to Razorpay.

Replies become small frozen records with the fields we keep, so phone numbers, emails
and full UPI ids never travel further than this file.
"""

from dataclasses import dataclass

import razorpay
from django.conf import settings
from razorpay import errors

from .models import PaymentAttempt, PaymentRefund

TIMEOUT_SECONDS = 10


class GatewayError(Exception):
    """Razorpay did not do what we asked."""


class GatewayUnavailable(GatewayError):
    """No answer we can use: whether Razorpay acted is unknown."""


class GatewayRejected(GatewayError):
    """Razorpay understood and refused."""


class MalformedEntity(GatewayError):
    """A payment or refund without the fields every one of them has."""


@dataclass(frozen=True)
class GatewayPayment:
    """One attempt to pay, as Razorpay describes it."""

    id: str
    razorpay_order_id: str
    amount_paise: int
    currency: str
    status: PaymentAttempt.Status
    refunded_paise: int
    method: str
    upi_id_masked: str
    error_code: str

    @classmethod
    def from_entity(cls, entity: dict) -> 'GatewayPayment':
        try:
            return cls(
                id=entity['id'],
                razorpay_order_id=entity['order_id'] or '',
                amount_paise=int(entity['amount']),
                currency=entity['currency'],
                status=_attempt_status(entity['status']),
                refunded_paise=int(entity.get('amount_refunded') or 0),
                method=entity.get('method') or '',
                upi_id_masked=mask_upi_id(entity.get('vpa')),
                error_code=entity.get('error_code') or '',
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise MalformedEntity(f'Not a Razorpay payment: {exc!r}') from exc


@dataclass(frozen=True)
class GatewayRefund:
    """One refund, as Razorpay describes it. `receipt` is our own key, if we asked for it."""

    id: str
    razorpay_payment_id: str
    amount_paise: int
    status: PaymentRefund.Status
    receipt: str

    @classmethod
    def from_entity(cls, entity: dict) -> 'GatewayRefund':
        try:
            return cls(
                id=entity['id'],
                razorpay_payment_id=entity['payment_id'],
                amount_paise=int(entity['amount']),
                status=PaymentRefund.Status(entity['status'].upper()),
                receipt=entity.get('receipt') or '',
            )
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise MalformedEntity(f'Not a Razorpay refund: {exc!r}') from exc


def _attempt_status(razorpay_status: str) -> PaymentAttempt.Status:
    # To us a refunded payment is a captured one: our refund rows say what went back.
    if razorpay_status == 'refunded':
        return PaymentAttempt.Status.CAPTURED
    return PaymentAttempt.Status(razorpay_status.upper())


def mask_upi_id(upi_id: str | None) -> str:
    """'lakshmi@okbank' -> 'l***@okbank'."""
    if not upi_id:
        return ''
    name, at, handle = upi_id.partition('@')
    return f'{name[:1]}***@{handle}' if at else '***'


def is_configured() -> bool:
    return bool(settings.RAZORPAY_KEY_ID and settings.RAZORPAY_KEY_SECRET)


def get_client() -> razorpay.Client:
    return razorpay.Client(auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET))


def _call(method, *args, **options):
    try:
        return method(*args, timeout=TIMEOUT_SECONDS, **options)
    except errors.BadRequestError as exc:
        raise GatewayRejected(f'Razorpay refused: {exc}') from exc
    except (errors.GatewayError, errors.ServerError) as exc:
        raise GatewayUnavailable(f'Razorpay is in trouble: {exc}') from exc
    # Every network error of the SDK's HTTP library is an OSError. Its text holds the
    # address with a payment reference, so only its name is kept.
    except OSError as exc:
        raise GatewayUnavailable(f'Razorpay did not answer: {type(exc).__name__}') from exc


def check_keys() -> None:
    """Raise unless Razorpay accepts our keys. Reads one order and changes nothing."""
    _call(get_client().order.all, {'count': 1})


def create_order(*, amount_paise: int, currency: str, receipt: str) -> str:
    """Open a Razorpay order for this amount and return its id."""
    reply = _call(get_client().order.create, data={
        'amount': amount_paise,
        'currency': currency,
        'receipt': receipt,
        'payment_capture': 1,   # take the money at once, not in a second step
    })
    return reply['id']


def fetch_payment(razorpay_payment_id: str) -> GatewayPayment:
    reply = _call(get_client().payment.fetch, razorpay_payment_id)
    return GatewayPayment.from_entity(reply)


def fetch_order_payments(razorpay_order_id: str) -> list[GatewayPayment]:
    reply = _call(get_client().order.payments, razorpay_order_id)
    return [GatewayPayment.from_entity(entity) for entity in reply['items']]


def fetch_refunds(razorpay_payment_id: str) -> list[GatewayRefund]:
    # 100 is the most Razorpay gives at once; it gives 10 when not asked.
    reply = _call(
        get_client().payment.fetch_multiple_refund, razorpay_payment_id, data={'count': 100},
    )
    # Oldest first: attention.py works out what is still owed from the order they are stored in.
    entities = sorted(reply['items'], key=lambda entity: entity.get('created_at') or 0)
    return [GatewayRefund.from_entity(entity) for entity in entities]


def refund(*, razorpay_payment_id: str, amount_paise: int, key: str) -> GatewayRefund:
    """Send one refund. The same key sent again returns the same refund."""
    reply = _call(
        get_client().payment.refund, razorpay_payment_id,
        data={'amount': amount_paise, 'receipt': key},
        headers={'X-Refund-Idempotency': key},
    )
    return GatewayRefund.from_entity(reply)
