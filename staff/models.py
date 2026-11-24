"""Staff (mill operators) sign-in tokens.

Staff are different from Customers. Customers log in by *phone + OTP* (see the
`accounts` app). Staff — the people running the mill and admin console — log in with a
*username + password*, so we reuse Django's built-in `auth.User` (which already hashes
passwords and powers the /admin site) instead of hand-rolling password handling.

This mirrors `accounts.AuthToken`: after a staff member proves their password once, we
mint a random secret string here. The admin app stores it and sends
`Authorization: Token <key>` on every later request, so the password is never resent.
"""

from django.conf import settings
from django.db import models
from django.utils import timezone


class StaffSignupGate(models.Model):
    """The durable, one-time claim for first-staff self-registration.

    The migration creates exactly the row with primary key 1. ``claim_once`` performs
    one conditional UPDATE, so the database â€” not Python timing â€” chooses one winner.
    Keeping this state outside auth.User means deleting or demoting staff cannot reopen
    anonymous registration.
    """

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    claimed_at = models.DateTimeField(null=True, blank=True, editable=False)

    @classmethod
    def claim_once(cls) -> bool:
        updated = cls.objects.filter(pk=1, claimed_at__isnull=True).update(
            claimed_at=timezone.now(),
        )
        return updated == 1

    def __str__(self):
        return 'Staff signup claimed' if self.claimed_at else 'Staff signup available'


class StaffToken(models.Model):
    """A random secret a signed-in staff member sends to prove who they are."""

    key = models.CharField(max_length=40, unique=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,          # Django's built-in auth.User
        on_delete=models.CASCADE,
        related_name='staff_tokens',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.user} · {self.key[:6]}…'
