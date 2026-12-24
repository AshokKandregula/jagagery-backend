"""Correcting a product and its packs in one step: everything is saved, or nothing."""

from django.db import IntegrityError, transaction
from rest_framework import serializers

from catalog.models import Product, ProductVariant

from .serializers import StaffProductVariantCreateSerializer, gst_rate_field

MOST_PACKS = 100
NEEDED_FOR_A_NEW_PACK = ['form', 'pack_size_grams', 'price', 'mrp']
SKU_TAKEN = 'This SKU is already used.'
IN_USE = (
    'This pack has stock or orders, so its form and size stay. '
    'Stop selling it and add a new pack instead.'
)


def sku_is_taken(sku: str, pack: ProductVariant | None) -> bool:
    return ProductVariant.objects.filter(sku=sku).exclude(pk=pack and pack.pk).exists()


def is_in_use(pack: ProductVariant) -> bool:
    """Orders and stock read the form and size from the pack, so changing them rewrites both."""
    return pack.inventory_items.exists() or pack.orderitem_set.exists()


class StaffPackEditSerializer(StaffProductVariantCreateSerializer):
    """One pack: with an id it is changed, without one it is added."""

    id = serializers.IntegerField(required=False)
    # Uniqueness is checked where the pack itself is known.
    sku = serializers.CharField(
        max_length=30, allow_blank=True, allow_null=True, required=False,
        help_text='Optional unique code; whitespace-only values are stored as null.',
    )

    class Meta:
        model = ProductVariant
        fields = ['id', *StaffProductVariantCreateSerializer.Meta.fields, 'is_active']

    def validate(self, attrs):
        return attrs   # price against MRP needs the stored pack: see the product


class StaffProductEditSerializer(serializers.ModelSerializer):
    """The parts of a product staff can correct. Packs that are left out stay as they are."""

    gst_rate = gst_rate_field(required=False)
    variants = StaffPackEditSerializer(many=True, required=False, max_length=MOST_PACKS)

    class Meta:
        model = Product
        fields = ['name', 'subtitle', 'description', 'gst_rate', 'variants']

    def validate_variants(self, rows):
        packs = {pack.pk: pack for pack in self.instance.variants.all()}
        errors, skus = [], set()
        for row in rows:
            errors.append(self._pack_errors(row, packs))
            sku = row.get('sku')
            if sku and sku in skus:
                errors[-1]['sku'] = ['Each provided SKU must be unique.']
            skus.add(sku)
        if any(errors):
            raise serializers.ValidationError(errors)
        if len(packs) + sum('id' not in row for row in rows) > MOST_PACKS:
            raise serializers.ValidationError(f'A product has at most {MOST_PACKS} packs.')
        on_sale = {pk: pack.is_active for pk, pack in packs.items()}
        for number, row in enumerate(rows):
            key = row.get('id', f'new {number}')
            on_sale[key] = row.get('is_active', on_sale.get(key, True))
        if self.instance.is_published and not any(on_sale.values()):
            raise serializers.ValidationError(
                'A published product needs at least one pack on sale.',
            )
        return rows

    @staticmethod
    def _pack_errors(row, packs):
        pack = packs.get(row.get('id'))
        if 'id' in row and pack is None:
            return {'id': ['This pack is not part of this product.']}
        if pack is None:
            missing = [field for field in NEEDED_FOR_A_NEW_PACK if field not in row]
            if missing:
                return {field: ['This field is required.'] for field in missing}
        errors = {}
        if row.get('price', pack and pack.price) > row.get('mrp', pack and pack.mrp):
            errors['mrp'] = ['Must be greater than or equal to price.']
        if row.get('sku') and sku_is_taken(row['sku'], pack):
            errors['sku'] = [SKU_TAKEN]
        changed = [
            field for field in ('form', 'pack_size_grams')
            if pack and row.get(field, getattr(pack, field)) != getattr(pack, field)
        ]
        if changed and is_in_use(pack):
            errors.update({field: [IN_USE] for field in changed})
        return errors

    def update(self, product, validated_data):
        rows = validated_data.pop('variants', [])
        if validated_data:
            for field, value in validated_data.items():
                setattr(product, field, value)
            product.save(update_fields=[*validated_data, 'updated_at'])
        packs = {pack.pk: pack for pack in product.variants.all()}
        for row in rows:
            changes = {field: value for field, value in row.items() if field != 'id'}
            pack = packs.get(row.get('id')) or ProductVariant(product=product)
            for field, value in changes.items():
                setattr(pack, field, value)
            pack.save(update_fields=[*changes, 'updated_at'] if pack.pk else None)
        return product


def edit_product(product: Product, data) -> None:
    """Check and save the changes, or raise a ValidationError and change nothing."""
    try:
        with transaction.atomic():
            # Two people saving at once: the second is checked against what the first saved.
            locked = Product.objects.select_for_update().get(pk=product.pk)
            serializer = StaffProductEditSerializer(locked, data=data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
    except IntegrityError as exc:
        packs = {pack.pk: pack for pack in product.variants.all()}
        errors = [
            {'sku': [SKU_TAKEN]}
            if row.get('sku') and sku_is_taken(row['sku'], packs.get(row.get('id'))) else {}
            for row in serializer.validated_data.get('variants', [])
        ]
        if not any(errors):
            raise
        raise serializers.ValidationError({'variants': errors}) from exc
