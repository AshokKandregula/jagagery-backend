"""Permission gate for staff-only endpoints."""

from rest_framework.permissions import BasePermission


class IsStaff(BasePermission):
    """Allow only an authenticated Django user whose `is_staff` flag is True.

    A Customer (attached by CustomerTokenAuthentication) has no `is_staff` attribute,
    so `getattr(..., False)` denies them -> DRF returns 403. An unauthenticated request
    has no successful authenticator, so DRF returns 401 instead. That 401-vs-403 split
    is exactly what the tests assert.
    """

    message = 'Staff access required.'

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        return bool(
            user
            and user.is_authenticated
            and getattr(user, 'is_staff', False)
        )
