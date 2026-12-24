"""Sign-in codes: making them, checking them, and every limit on both.

The limits are counted from the codes in the database, so they hold for every server process.
"""

import math
import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from . import sms
from .models import OtpCode, SignInLock

CODE_LIFETIME = timedelta(minutes=5)
RESEND_WAIT = timedelta(seconds=30)
LIMIT_WINDOW = timedelta(hours=1)
MAX_CODES_PER_PHONE = 5        # in LIMIT_WINDOW (hub ticket 37)
MAX_CODES_PER_ADDRESS = 30     # in LIMIT_WINDOW; mobile networks put many customers behind one
MAX_WRONG_TRIES = 5
LOCK_ROWS = 256

EXPIRED = 'This code has expired. Ask for a new one.'
TOO_MANY_TRIES = 'Too many wrong tries. Ask for a new code.'


class TooManyCodes(Exception):
    """A limit was reached. `retry_after` is the number of seconds until it is not."""

    def __init__(self, message, free_at):
        super().__init__(message)
        self.retry_after = max(1, math.ceil((free_at - timezone.now()).total_seconds()))


class CodeRefused(Exception):
    """The code does not sign anybody in. The message is for the customer."""


def send_new_code(phone: str, address: str) -> None:
    """Send a new code, which replaces the old one. Raises TooManyCodes or sms.SmsNotSent."""
    address_hash = _scramble('address', address)
    code = f'{secrets.randbelow(1_000_000):06d}'
    with transaction.atomic():
        _queue_behind(_scramble('phone', phone), address_hash)
        _remove_uncounted_codes()
        _check_limits(phone, address_hash)
        otp = OtpCode.objects.create(
            phone=phone, code_hash=_scramble('code', phone, code), address_hash=address_hash,
            expires_at=timezone.now() + CODE_LIFETIME,
        )
    try:
        sms.send_code(phone, code)
    except sms.SmsNotSent:
        otp.delete()   # so that the customer can try again at once
        raise


def use_code(phone: str, code: str) -> None:
    """Use up the newest code of this phone, or raise CodeRefused."""
    # Raised outside the transaction: a wrong try has to be saved.
    with transaction.atomic():
        refusal = _try_code(phone, code)
    if refusal:
        raise CodeRefused(refusal)


def _try_code(phone: str, code: str) -> str:
    """Record one try. Returns why the code is refused, or '' when it is right."""
    otp = OtpCode.objects.select_for_update().filter(phone=phone).first()   # newest first
    if otp is None or not otp.is_valid():
        return EXPIRED
    if otp.wrong_tries >= MAX_WRONG_TRIES:
        return TOO_MANY_TRIES
    if constant_time_compare(otp.code_hash, _scramble('code', phone, code)):
        otp.is_used = True
        otp.save(update_fields=['is_used'])
        return ''
    otp.wrong_tries += 1
    otp.save(update_fields=['wrong_tries'])
    left = MAX_WRONG_TRIES - otp.wrong_tries
    if left == 0:
        return TOO_MANY_TRIES
    return f'That code is not right. You have {left} {"try" if left == 1 else "tries"} left.'


def _check_limits(phone: str, address_hash: str) -> None:
    now = timezone.now()
    counted = OtpCode.objects.filter(created_at__gt=now - LIMIT_WINDOW)
    for limit, codes, message in [
        (MAX_CODES_PER_PHONE, counted.filter(phone=phone),
         'Too many codes for this number. Please try again later.'),
        (MAX_CODES_PER_ADDRESS, counted.filter(address_hash=address_hash),
         'Too many codes were asked for from your connection. Please try again later.'),
    ]:
        sent_at = list(codes.values_list('created_at', flat=True)[:limit])   # newest first
        if len(sent_at) == limit:
            raise TooManyCodes(message, free_at=sent_at[-1] + LIMIT_WINDOW)

    newest = counted.filter(phone=phone).first()
    if newest and newest.created_at + RESEND_WAIT > now:
        raise TooManyCodes(
            'Please wait a moment before asking for another code.',
            free_at=newest.created_at + RESEND_WAIT,
        )


def _remove_uncounted_codes() -> None:
    """Keep no phone number of somebody who only asked for a code."""
    stale = OtpCode.objects.filter(created_at__lte=timezone.now() - LIMIT_WINDOW)
    # skip_locked: two requests that clean up at once must not wait for each other.
    ids = list(stale.select_for_update(skip_locked=True).values_list('pk', flat=True))
    OtpCode.objects.filter(pk__in=ids).delete()


def _queue_behind(*keys: str) -> None:
    """Let requests for one phone, or from one address, pass one at a time.

    A phone's first request has no code to lock yet, so they queue on a fixed set of rows
    that say nothing about anybody.
    """
    numbers = sorted({int(key[:8], 16) % LOCK_ROWS for key in keys})
    for number in numbers:
        SignInLock.objects.get_or_create(pk=number)
        SignInLock.objects.select_for_update().get(pk=number)


def _scramble(purpose: str, *parts: str) -> str:
    """A keyed hash: without SECRET_KEY, six digits cannot be guessed back from the database."""
    return salted_hmac(
        f'accounts.sign_in_codes.{purpose}', ':'.join(parts), algorithm='sha256',
    ).hexdigest()
