"""Rupees to whole paise and back. Razorpay and our ledger count in paise."""

from decimal import Decimal

PAISE_PER_RUPEE = 100


def to_paise(rupees: Decimal) -> int:
    paise = rupees * PAISE_PER_RUPEE
    if paise != int(paise):
        raise ValueError('An amount cannot hold part of a paisa.')
    return int(paise)


def from_paise(paise: int) -> Decimal:
    return (Decimal(paise) / PAISE_PER_RUPEE).quantize(Decimal('0.01'))
