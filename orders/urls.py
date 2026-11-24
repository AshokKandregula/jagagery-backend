"""Order + address routes, mounted under /api/ by config/urls.py."""

from rest_framework.routers import DefaultRouter

from .views import AddressViewSet, OrderViewSet, WholesaleQuoteViewSet

router = DefaultRouter()
router.register('orders', OrderViewSet, basename='order')
router.register('addresses', AddressViewSet, basename='address')
router.register('wholesale-quotes', WholesaleQuoteViewSet, basename='wholesale-quote')

urlpatterns = router.urls
