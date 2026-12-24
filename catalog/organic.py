"""When a text claims to be organic. Pure functions: no models, no database."""

import re

# The word itself and words built on it ('organically'), but not 'inorganic'.
# Read by the database too, so it keeps to syntax PostgreSQL and SQLite share.
ORGANIC_PATTERN = r'(^|[^a-z])organic'

NOT_CERTIFIED_MESSAGE = (
    'This product says "organic" but has no valid organic certificate, '
    'so the shop does not show it.'
)

EXPIRED_MESSAGE = 'The organic certificate has expired, so the shop does not show it.'


def says_organic(*texts: str) -> bool:
    return any(re.search(ORGANIC_PATTERN, text, re.IGNORECASE) for text in texts)
