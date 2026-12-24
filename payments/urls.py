"""Payment routes, mounted under /api/ by config/urls.py."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .order_history import OrderHistoryView, OrderPaymentView
from .views import PaymentViewSet, RazorpayWebhookView

router = DefaultRouter()
router.register('payments', PaymentViewSet, basename='payment')

urlpatterns = [
    path('order-history/', OrderHistoryView.as_view(), name='order-history'),
    path('orders/<int:order_id>/payment/', OrderPaymentView.as_view(), name='order-payment'),
    path('payments/webhooks/razorpay/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
    *router.urls,
]
