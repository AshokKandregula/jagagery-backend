"""JSON shapes of the public catalog: products, their packs and the lot on sale."""

from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field

from .models import Batch, InventoryItem, OrganicCertificate, Product, ProductVariant
from .unit_price import price_per_kg


class CurrentLotSerializer(serializers.Serializer):
    """Typed public lot proof shared by product and variant responses."""

    id = serializers.IntegerField()
    code = serializers.CharField()
    pressed_on = serializers.DateField()
    best_before = serializers.DateField()
    pressed_kg = serializers.DecimalField(max_digits=9, decimal_places=2)
    remaining_kg = serializers.DecimalField(max_digits=9, decimal_places=2)
    purity_note = serializers.CharField(allow_blank=True)
    sulphur = serializers.CharField(allow_null=True)
    moisture_pct = serializers.DecimalField(
        max_digits=4, decimal_places=1, allow_null=True,
    )
    lab = serializers.CharField(allow_blank=True)
    mill = serializers.CharField(allow_blank=True)
    farms = serializers.CharField(allow_blank=True)


def allocation_lot_payload(allocation) -> dict:
    """Return customer-safe lot facts; an uncleared lab report counts as no report."""
    batch = allocation.batch
    report = getattr(batch, 'lab_report', None)
    if report and not report.is_cleared:
        report = None
    return CurrentLotSerializer({
        'id': batch.id,
        'code': batch.batch_code,
        'pressed_on': batch.manufactured_on,
        'best_before': getattr(report, 'best_before', None) or batch.expires_on,
        'pressed_kg': batch.pressed_kg,
        'remaining_kg': batch.remaining_kg,
        'purity_note': batch.purity_note,
        'sulphur': report.sulphur_label if report else None,
        'moisture_pct': getattr(report, 'moisture_pct', None),
        'lab': getattr(report, 'lab_name', ''),
        'mill': getattr(getattr(batch, 'origin', None), 'mill', ''),
        'farms': getattr(getattr(batch, 'origin', None), 'farms', ''),
    }).data


class OrganicCertificateSerializer(serializers.ModelSerializer):
    """The certificate behind the word organic."""

    class Meta:
        model = OrganicCertificate
        fields = ['number', 'certifier', 'valid_until_on']


class ProductVariantSerializer(serializers.ModelSerializer):
    """Turns a ProductVariant into JSON (a single pack: size, price, etc.)."""

    # Add a friendly label field on top of the raw 'form' code.
    # source='get_form_display' calls the model's auto-made method (returns "Powder").
    form_display = serializers.CharField(source='get_form_display', read_only=True)
    is_available = serializers.SerializerMethodField()
    available_quantity = serializers.SerializerMethodField()
    current_lot = serializers.SerializerMethodField()
    unit_price_per_kg = serializers.SerializerMethodField()

    def _sellable_allocations(self, obj):
        prefetched = getattr(obj, 'sellable_allocations', None)
        if prefetched is not None:
            return prefetched
        return list(
            InventoryItem.objects.sellable()
            .filter(variant=obj)
            .select_related('batch__lab_report', 'batch__origin')
            .order_by('-batch__manufactured_on', '-batch_id')
        )

    def get_is_available(self, obj) -> bool:
        return bool(self._sellable_allocations(obj))

    def get_available_quantity(self, obj) -> int:
        return sum(row.quantity for row in self._sellable_allocations(obj))

    @extend_schema_field(CurrentLotSerializer(allow_null=True))
    def get_current_lot(self, obj) -> dict | None:
        allocations = self._sellable_allocations(obj)
        return allocation_lot_payload(allocations[0]) if allocations else None

    @extend_schema_field(
        serializers.DecimalField(max_digits=11, decimal_places=2, allow_null=True),
    )
    def get_unit_price_per_kg(self, obj) -> str | None:
        per_kg = price_per_kg(obj.price, obj.pack_size_grams)
        return None if per_kg is None else str(per_kg)

    class Meta:
        model = ProductVariant
        fields = [
            'id', 'sku', 'form', 'form_display', 'pack_size_grams',
            'price', 'mrp', 'unit_price_per_kg', 'is_sample', 'is_active', 'is_available',
            'available_quantity', 'current_lot',
        ]


class ProductSerializer(serializers.ModelSerializer):
    """Turns a Product into JSON, with its variants nested inside."""

    jaggery_type_display = serializers.CharField(
        source='get_jaggery_type_display', read_only=True
    )
    # Nested serializer: embed all of this product's variants as a JSON list.
    # 'variants' is the related_name we set on the ProductVariant ForeignKey.
    variants = ProductVariantSerializer(many=True, read_only=True)
    is_available = serializers.SerializerMethodField()
    current_lot = serializers.SerializerMethodField()
    is_in_shop = serializers.BooleanField(
        read_only=True,
        help_text='False for a draft, and for a product that says organic without a certificate.',
    )
    organic_certificate = OrganicCertificateSerializer(
        source='valid_organic_certificate', read_only=True, allow_null=True,
        help_text='Set only while the certificate is valid.',
    )

    def _sellable_allocations(self, obj):
        rows = []
        for variant in obj.variants.all():
            prefetched = getattr(variant, 'sellable_allocations', None)
            if prefetched is None:
                prefetched = list(
                    InventoryItem.objects.sellable()
                    .filter(variant=variant)
                    .select_related('batch__lab_report', 'batch__origin')
                )
            rows.extend(prefetched)
        return sorted(
            rows,
            key=lambda row: (row.batch.manufactured_on, row.batch_id),
            reverse=True,
        )

    def get_is_available(self, obj) -> bool:
        return bool(self._sellable_allocations(obj))

    @extend_schema_field(CurrentLotSerializer(allow_null=True))
    def get_current_lot(self, obj) -> dict | None:
        allocations = self._sellable_allocations(obj)
        return allocation_lot_payload(allocations[0]) if allocations else None

    class Meta:
        model = Product
        fields = [
            'id', 'name', 'jaggery_type', 'jaggery_type_display',
            'description', 'subtitle', 'use_cases', 'nutrition', 'rating', 'review_count',
            'is_published', 'is_in_shop', 'is_available', 'gst_rate', 'variants', 'current_lot',
            'country_of_origin', 'organic_certificate',
        ]


class BatchSerializer(serializers.ModelSerializer):
    """Turns a Batch into JSON, exposing the computed is_expired property."""

    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = Batch
        fields = [
            'id', 'batch_code', 'manufactured_on', 'expires_on',
            'purity_note', 'pressed_kg', 'remaining_kg', 'status', 'is_expired',
        ]
