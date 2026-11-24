"""Custom DRF authentication: identify a customer from their auth token.

How DRF authentication works: on every request, DRF calls each authenticator's
`authenticate(request)`. Return `None` to say "not my kind of auth, try the next one",
return `(user, auth)` to log the request in, or raise `AuthenticationFailed` to reject.

Clients send the header:   Authorization: Token <the-40-char-key>
"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from rest_framework import authentication, exceptions

from .models import AuthToken


class CustomerTokenAuthentication(authentication.BaseAuthentication):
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
            token = AuthToken.objects.select_related('customer').get(key=key)
        except AuthToken.DoesNotExist:
            raise exceptions.AuthenticationFailed('Invalid or expired token.')

        # DRF puts `token.customer` on request.user and `token` on request.auth.
        return (token.customer, token)

    def authenticate_header(self, request):
        # Presence of this method makes DRF answer failed/absent auth with HTTP 401
        # (Unauthorized) + this WWW-Authenticate scheme, instead of a generic 403.
        return self.keyword


class CustomerTokenScheme(OpenApiAuthenticationExtension):
    """Tells drf-spectacular how to document our custom token auth in the OpenAPI schema."""

    target_class = 'accounts.authentication.CustomerTokenAuthentication'
    name = 'TokenAuth'

    def get_security_definition(self, auto_schema):
        return {
            'type': 'apiKey',
            'in': 'header',
            'name': 'Authorization',
            'description': 'Token auth. Send header:  Authorization: Token <key>',
        }

