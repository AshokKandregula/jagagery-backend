"""Error reports for a public server: what kind of error and where, never whose data.

The message of an error can quote a customer's row, and the request holds tokens and
addresses, so neither is written to the log or mailed.
"""

import logging
import time
import traceback

from django.conf import settings
from django.core.mail import send_mail

QUIET_SECONDS = 600   # the same error is mailed at most this often by one server process


def describe_error(error: BaseException) -> str:
    """The error and its causes: their types and the lines they passed through."""
    parts = []
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        places = [
            f'  {frame.filename}:{frame.lineno} in {frame.name}'
            for frame in traceback.extract_tb(error.__traceback__)
        ]
        parts.append('\n'.join([type(error).__name__, *places]))
        error = error.__cause__ or error.__context__
    return '\ncaused by '.join(parts)


class PlaceFormatter(logging.Formatter):
    """A log line, followed by the type and the place of the error."""

    def format(self, record):
        # The standard formatter keeps the full traceback, message included, on the record.
        plain = logging.makeLogRecord({**record.__dict__, 'exc_info': None, 'exc_text': None})
        line = super().format(plain)
        error = record.exc_info[1] if record.exc_info else None
        return f'{line}\n{describe_error(error)}' if error else line


class AlertEmailHandler(logging.Handler):
    """Mails an error to ALERT_EMAILS."""

    def __init__(self, level=logging.NOTSET, clock=time.monotonic):
        super().__init__(level)
        self.setFormatter(PlaceFormatter('{levelname} {name}\n{message}', style='{'))
        self._clock = clock
        self._last_sent = {}

    def emit(self, record):
        if not settings.ALERT_EMAILS or self._was_sent_lately(record):
            return
        try:
            subject = f'[Shop server] {record.getMessage()}'.splitlines()[0][:150]
            send_mail(subject, self.format(record), None, settings.ALERT_EMAILS)
        except Exception:
            self.handleError(record)   # to the server's own log; an alert must not break a request

    def _was_sent_lately(self, record):
        now = self._clock()
        place = _place(record)
        last = self._last_sent.get(place)
        if last is not None and now - last < QUIET_SECONDS:
            return True
        self._last_sent[place] = now
        return False


def _place(record):
    error = record.exc_info[1] if record.exc_info else None
    frames = traceback.extract_tb(error.__traceback__) if error else []
    if frames:
        return type(error).__name__, frames[-1].filename, frames[-1].lineno
    # Django reports every failed answer from one line, so the address tells them apart.
    address = getattr(getattr(record, 'request', None), 'path', '')
    return record.pathname, record.lineno, address
