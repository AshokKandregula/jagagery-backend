"""Auth routes, mounted under /api/auth/ by config/urls.py."""

from django.urls import path

from .views import MeView, OtpRequestView, OtpVerifyView, SignOutView

urlpatterns = [
    path('otp/request/', OtpRequestView.as_view(), name='otp-request'),
    path('otp/verify/', OtpVerifyView.as_view(), name='otp-verify'),
    path('me/', MeView.as_view(), name='me'),
    path('sign-out/', SignOutView.as_view(), name='sign-out'),
]
