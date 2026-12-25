"""One spelling for one phone number, so that one customer is one record."""

import re

INDIAN_MOBILE_MESSAGE = 'Enter a 10-digit Indian mobile number.'

_INDIAN_MOBILE = re.compile(r'(?:\+91|91|0)?([6-9][0-9]{9})')


def normalise_indian_mobile(raw: str) -> str:
    """'098450 22319' becomes '+919845022319'. ValueError when it is no Indian mobile number."""
    match = _INDIAN_MOBILE.fullmatch(re.sub(r'[\s-]', '', raw))
    if match is None:
        raise ValueError(INDIAN_MOBILE_MESSAGE)
    return f'+91{match.group(1)}'
