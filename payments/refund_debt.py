"""How much of a payment's failed refunds the customer is still waiting for. Pure rules."""

from datetime import datetime


def unreturned_paise(refunds: list[tuple[int, datetime, datetime | None]]) -> int:
    """Replay refunds in the order things happened.

    Each refund is (amount, when it was sent, when it failed or None). A failure leaves
    its amount owed; a refund sent after that pays off what is owed, up to its amount.
    """
    events = [(sent_at, False, amount) for amount, sent_at, _ in refunds]
    events += [(failed_at, True, amount) for amount, _, failed_at in refunds if failed_at]
    owed = 0
    for _, has_failed, amount in sorted(events):
        owed = owed + amount if has_failed else owed - min(owed, amount)
    return owed
