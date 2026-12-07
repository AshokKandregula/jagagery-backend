"""Order + address routes, mounted under /api/ by config/urls.py."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .offers import OfferListView
from .views import AddressViewSet, OrderViewSet, WholesaleQuoteViewSet

router = DefaultRouter()
router.register('orders', OrderViewSet, basename='order')
router.register('addresses', AddressViewSet, basename='address')
router.register('wholesale-quotes', WholesaleQuoteViewSet, basename='wholesale-quote')

urlpatterns = [
    path('offers/', OfferListView.as_view(), name='offer-list'),   # public, read-only
    *router.urls,
]
