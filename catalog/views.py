from django.db.models import Prefetch
from rest_framework import viewsets

from .models import InventoryItem, Product
from .serializers import ProductSerializer


class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    """Public, read-only catalog API: list published products and view one.

    ReadOnlyModelViewSet gives us two endpoints automatically:
      - GET /api/products/      -> list
      - GET /api/products/{id}/ -> detail
    """

    serializer_class = ProductSerializer

    def get_queryset(self):
        # Which rows the API exposes. PRD FR-1: only PUBLISHED products,
        # and none that says organic without proof.
        # prefetch_related('variants') loads all variants efficiently (avoids the
        # "N+1 queries" problem when the serializer nests them).
        sellable_inventory = (
            InventoryItem.objects.sellable()
            .select_related('batch__lab_report', 'batch__origin')
            .order_by('-batch__manufactured_on', '-batch_id')
        )
        queryset = (
            Product.objects
            .in_the_shop()
            .select_related('organic_certificate')
            .prefetch_related(
                'variants',
                Prefetch(
                    'variants__inventory_items',
                    queryset=sellable_inventory,
                    to_attr='sellable_allocations',
                ),
            )
            .order_by('name')
        )

        # --- Listing filters (design 3a: "filter by form, not by noise") ---
        # Read optional query params from the URL, e.g.
        #   /api/products/?form=BLOCK        -> products that have a BLOCK variant
        #   /api/products/?pack_size=500     -> products with a 500 g variant
        # We filter on the RELATED variant fields ('variants__<field>'). distinct()
        # removes duplicate products when several variants match.
        form = self.request.query_params.get('form')
        if form:
            queryset = queryset.filter(
                variants__form=form.upper(), variants__is_active=True,
            ).distinct()

        pack_size = self.request.query_params.get('pack_size')
        if pack_size and pack_size.isdigit():
            queryset = queryset.filter(
                variants__pack_size_grams=int(pack_size), variants__is_active=True,
            ).distinct()

        return queryset
