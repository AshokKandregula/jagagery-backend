"""Accounts: phone-first customers, one-time passcodes, DPDP consent, auth tokens.

Design screens 3d/3j: "We'll text a six-digit code. No password to forget." plus an
explicit DPDP consent checkbox, with marketing kept as a SEPARATE opt-in.

We deliberately do NOT reuse Django's built-in User model here: our customers log in
by phone number with an OTP, not a username/password, so a small purpose-built model
is clearer than bending the auth.User. (Django's User still powers the /admin login.)
"""

from django.db import models
from django.utils import timezone


class Customer(models.Model):
    """A shopper, identified by phone number (their login handle)."""

    phone = models.CharField(max_length=20, unique=True)   # e.g. '+919845022319'
    name = models.CharField(max_length=120, blank=True)    # filled at checkout, optional at signup
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name or self.phone

    # DRF's IsAuthenticated permission checks `request.user.is_authenticated`.
    # When our token auth attaches a Customer as request.user, this makes that check pass.
    @property
    def is_authenticated(self):
        return True


class OtpCode(models.Model):
    """A one-time 6-digit passcode sent to a phone to prove ownership of the number."""

    phone = models.CharField(max_length=20)          # not unique: a phone can request several
    # Never the digits themselves: a keyed hash (sign_in_codes.py). The column is still `code`.
    code_hash = models.CharField(max_length=64, db_column='code')
    address_hash = models.CharField(max_length=64, blank=True)   # who asked, for the limits
    wrong_tries = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()              # after this moment the code is dead
    is_used = models.BooleanField(default=False)     # a code may be redeemed only once

    class Meta:
        ordering = ['-created_at', '-pk']            # newest first

    def __str__(self):
        return f'OTP for {self.phone} ({"used" if self.is_used else "active"})'

    def is_valid(self):
        """True only if the code has not been used AND has not expired."""
        return (not self.is_used) and timezone.now() < self.expires_at


class SignInLock(models.Model):
    """A row that requests for sign-in codes queue on (sign_in_codes.py). It holds no data."""

    def __str__(self):
        return f'Lock {self.pk}'


class ConsentRecord(models.Model):
    """An auditable record that a customer agreed (or not) to a specific data purpose.

    DPDP Act: consent must be purpose-specific and evidenced. We store one row per
    purpose per grant, timestamped — never a single "agreed to everything" flag.
    """

    class Purpose(models.TextChoices):
        FULFILMENT = 'FULFILMENT', 'Order fulfilment'      # required to place orders
        MARKETING = 'MARKETING', 'Marketing messages'      # separate, optional opt-in

    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name='consents',
    )
    purpose = models.CharField(max_length=20, choices=Purpose.choices)
    granted = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        state = 'granted' if self.granted else 'declined'
        return f'{self.customer} · {self.get_purpose_display()} · {state}'


class AuthToken(models.Model):
    """A random secret string the client sends on every request to prove who it is.

    After OTP verification we mint one of these and return its `key`. The client stores
    it and sends `Authorization: Token <key>` on later calls. One customer can hold
    several tokens (e.g. one per device).
    """

    key = models.CharField(max_length=40, unique=True, db_index=True)
    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name='tokens',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.customer} · {self.key[:6]}…'
