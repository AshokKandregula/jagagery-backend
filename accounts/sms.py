"""The only way a sign-in code reaches a customer's phone.

No SMS provider is connected yet (hub ticket 37, part 2). When one is, it goes in `send_code`
and nothing else changes.
"""

import logging

from django.conf import settings

logger = logging.getLogger(__name__)


class SmsNotSent(Exception):
    """The code did not reach anybody. The message is for the customer."""


def send_code(phone: str, code: str) -> None:
    """Deliver the code, or raise SmsNotSent. In development it goes to the backend window."""
    if settings.DEBUG:
        logger.warning(
            'Development only, no SMS sent. Sign-in code for the phone ending in %s: %s',
            phone[-4:], code,
        )
        return
    raise SmsNotSent('We cannot send sign-in codes right now. Please try again later.')
