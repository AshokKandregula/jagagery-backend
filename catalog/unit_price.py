"""The price of one kilogram, as shown beside a pack. Pure functions."""

from decimal import ROUND_HALF_UP, Decimal

GRAMS_PER_KG = 1000


def price_per_kg(price: Decimal, pack_size_grams: int) -> Decimal | None:
    if not pack_size_grams:
        return None
    exact = price * GRAMS_PER_KG / pack_size_grams
    return exact.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
