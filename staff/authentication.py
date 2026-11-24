"""Identify a staff member from their `Authorization: Token <key>` header.

This is the twin of `accounts.authentication.CustomerTokenAuthentication`, but it looks
the key up in `StaffToken` (not `AuthToken`) and returns a Django `auth.User`.

Both authenticators use the same header keyword ("Token"). DRF runs them in the order
listed on a view, and each returns None ("not my key") if it can't find the key — so a
customer key and a staff key never collide: the wrong authenticator simply passes.
"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework import authentication, exceptions

from .models import StaffToken


class StaffTokenAuthentication(authentication.BaseAuthentication):
    keyword = 'Token'

    def authenticate(self, request):
        header = authentication.get_authorization_header(request).split()

        # No header, or it doesn't start with "Token" -> not our concern.
        if not header or header[0].lower() != self.keyword.lower().encode():
            return None
        if len(header) != 2:
            raise exceptions.AuthenticationFailed('Invalid token header.')

        key = header[1].decode()
        try:
            token = StaffToken.objects.select_related('user').get(key=key)
        except StaffToken.DoesNotExist:
            # Not a staff key. Return None (not a failure) so a customer key on the
            # same header can still be tried / so anonymous access yields a clean 401.
            return None

        # DRF puts `token.user` on request.user and `token` on request.auth.
        return (token.user, token)

    def authenticate_header(self, request):
        # Presence of this method makes DRF answer missing/failed auth with HTTP 401.
        return self.keyword


class StaffTokenScheme(OpenApiAuthenticationExtension):
    """Documents the staff token scheme in the generated OpenAPI schema."""

    target_class = 'staff.authentication.StaffTokenAuthentication'
    name = 'StaffTokenAuth'

    def get_security_definition(self, auto_schema):
        return {
            'type': 'apiKey',
            'in': 'header',
            'name': 'Authorization',
            'description': 'Staff token auth. Send header:  Authorization: Token <key>',
        }
