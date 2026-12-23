"""Payment routes, mounted under /api/ by config/urls.py."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import PaymentViewSet, RazorpayWebhookView

router = DefaultRouter()
router.register('payments', PaymentViewSet, basename='payment')

urlpatterns = [
    path('payments/webhooks/razorpay/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
    *router.urls,
]
