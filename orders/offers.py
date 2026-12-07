"""Public offers: the coupons staff chose to advertise on the storefront.

Read-only and display-only. Whether a coupon actually applies, and for how
much, is still decided at checkout (`Coupon.discount_for`), never here.
"""

from rest_framework import generics, serializers
from rest_framework.permissions import AllowAny

from .models import Coupon


class OfferSerializer(serializers.ModelSerializer):
    """What a shopper may know about an advertised coupon — no id, no flags."""

    class Meta:
        model = Coupon
        fields = ['code', 'percent_off', 'amount_off', 'min_subtotal']
        read_only_fields = fields


class OfferListView(generics.ListAPIView):
    """Active coupons marked public, for banners on the storefront and the app."""

    serializer_class = OfferSerializer
    # Shoppers browse signed out, and a stale token must not hide the offers.
    authentication_classes = []
    permission_classes = [AllowAny]
    pagination_class = None   # a handful of rows; clients expect a plain list

    def get_queryset(self):
        return Coupon.objects.filter(is_active=True, is_public=True).order_by('code')
