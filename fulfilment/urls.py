from django.urls import path

from .views import OrderTrackingView

urlpatterns = [
    path('orders/<int:order_id>/tracking/', OrderTrackingView.as_view(), name='order-tracking'),
]
