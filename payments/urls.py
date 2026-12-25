"""Payment routes, mounted under /api/ by config/urls.py."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .order_changes import OrderCancellationView, SwitchToCashView
from .order_history import OrderHistoryView, OrderPaymentView
from .views import PaymentViewSet, RazorpayWebhookView

router = DefaultRouter()
router.register('payments', PaymentViewSet, basename='payment')

urlpatterns = [
    path('order-history/', OrderHistoryView.as_view(), name='order-history'),
    path('orders/<int:order_id>/payment/', OrderPaymentView.as_view(), name='order-payment'),
    path(
        'orders/<int:order_id>/cancellation/', OrderCancellationView.as_view(),
        name='order-cancellation',
    ),
    path(
        'orders/<int:order_id>/cash-on-delivery/', SwitchToCashView.as_view(),
        name='order-cash-on-delivery',
    ),
    path('payments/webhooks/razorpay/', RazorpayWebhookView.as_view(), name='razorpay-webhook'),
    *router.urls,
]
