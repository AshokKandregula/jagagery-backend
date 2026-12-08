"""GST arithmetic for orders (PRD FR-32). Pure functions: no models, no database.

Kept apart from the checkout serializer so the rules can be read and tested on
their own. Money is always `Decimal`, in rupees with two places.
"""

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

PAISA = Decimal('0.01')


def line_tax(taxable_value, rate_percent):
    """GST on one order line: taxable value × rate ÷ 100, to the nearest paisa.

    Half-up, because that is what a customer checking a receipt by hand expects.
    """
    return (taxable_value * rate_percent / Decimal('100')).quantize(PAISA, rounding=ROUND_HALF_UP)


def allocate_discount(line_totals, discount):
    """Share an order-level discount across its lines, in proportion to line totals.

    Goods are taxed on what the customer actually pays for them, so each line needs
    its own slice of the coupon discount. The slices must add up to exactly the
    discount — otherwise the taxable values would not reconcile with the order.

    Each share is first rounded *down* to the paisa; the few paise left over are then
    handed out one at a time to the lines that lost the most to rounding (ties go to
    the earlier line), so the result is deterministic.
    """
    subtotal = sum(line_totals, Decimal('0'))
    if not line_totals or subtotal <= 0 or discount <= 0:
        return [Decimal('0.00') for _ in line_totals]
    # A discount can never take more than the goods are worth; without this cap a
    # share could exceed its line and make the taxable value (and the tax) negative.
    discount = min(discount, subtotal)

    exact = [discount * line_total / subtotal for line_total in line_totals]
    shares = [value.quantize(PAISA, rounding=ROUND_DOWN) for value in exact]

    leftover_paise = int((discount - sum(shares)) / PAISA)
    by_lost_fraction = sorted(
        range(len(shares)), key=lambda i: (-(exact[i] - shares[i]), i),
    )
    for index in by_lost_fraction[:leftover_paise]:
        shares[index] += PAISA
    return shares
