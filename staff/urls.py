"""Staff routes, mounted under /api/staff/ by config/urls.py."""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .product_label import StaffProductLabelView
from .views import (
    StaffBatchViewSet,
    StaffCouponViewSet,
    StaffDashboardView,
    StaffInventoryViewSet,
    StaffLabReportViewSet,
    StaffLotOriginViewSet,
    StaffLoginView,
    StaffMeView,
    StaffOrderViewSet,
    StaffProductionStepViewSet,
    StaffProductViewSet,
    StaffSignupView,
    StaffWholesaleQuoteViewSet,
)

router = DefaultRouter()
router.register('orders', StaffOrderViewSet, basename='staff-order')
router.register('products', StaffProductViewSet, basename='staff-product')
router.register('batches', StaffBatchViewSet, basename='staff-batch')
router.register('inventory', StaffInventoryViewSet, basename='staff-inventory')
router.register('lab-reports', StaffLabReportViewSet, basename='staff-labreport')
router.register('lot-origins', StaffLotOriginViewSet, basename='staff-lotorigin')
router.register('production-steps', StaffProductionStepViewSet, basename='staff-productionstep')
router.register('coupons', StaffCouponViewSet, basename='staff-coupon')
router.register('wholesale-quotes', StaffWholesaleQuoteViewSet, basename='staff-wholesale-quote')

urlpatterns = [
    path('auth/signup/', StaffSignupView.as_view(), name='staff-signup'),
    path('auth/login/', StaffLoginView.as_view(), name='staff-login'),
    path('auth/me/', StaffMeView.as_view(), name='staff-me'),
    path('dashboard/', StaffDashboardView.as_view(), name='staff-dashboard'),
    path(
        'products/<int:product_id>/label/', StaffProductLabelView.as_view(),
        name='staff-product-label',
    ),
    *router.urls,
]
