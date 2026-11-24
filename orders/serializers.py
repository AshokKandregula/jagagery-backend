"""Serializers for addresses and the checkout (order-creation) flow."""

from decimal import Decimal

from django.db import transaction
from rest_framework import serializers

from catalog.models import InventoryItem, ProductVariant

from .models import (
    FREE_SHIP_THRESHOLD,
    SHIPPING_FLAT,
    Address,
    Coupon,
    Order,
    OrderItem,
    WholesaleQuote,
)


class AddressSerializer(serializers.ModelSerializer):
    class Meta:
        model = Address
        fields = ['id', 'name', 'phone', 'line', 'city', 'pincode', 'state']


# --- Checkout INPUT serializers (what the client posts) ---------------------

class OrderItemInputSerializer(serializers.Serializer):
    variant = serializers.PrimaryKeyRelatedField(queryset=ProductVariant.objects.all())
    quantity = serializers.IntegerField(min_value=1)


class OrderCreateSerializer(serializers.Serializer):
    """Validates a checkout request and builds the Order with server-side totals."""

    items = OrderItemInputSerializer(many=True)
    address = AddressSerializer()
    coupon = serializers.CharField(required=False, allow_blank=True)
    payment_method = serializers.ChoiceField(
        choices=Order.PaymentMethod.choices, required=False,
        default=Order.PaymentMethod.UPI,
    )

    def validate_items(self, items):
        if not items:
            raise serializers.ValidationError('An order needs at least one item.')
        return items

    def validate_coupon(self, code):
        if not code:
            return ''
        try:
            coupon = Coupon.objects.get(code=code.upper())
        except Coupon.DoesNotExist:
            raise serializers.ValidationError('Unknown coupon code.')
        if not coupon.is_active:
            raise serializers.ValidationError('This coupon is no longer active.')
        return coupon.code

    @transaction.atomic
    def create(self, validated_data):
        customer = self.context['customer']
        address = validated_data['address']

        # 1) Price every line from the DATABASE (never the client's numbers).
        subtotal = Decimal('0.00')
        computed_lines = []
        for line in validated_data['items']:
            variant = line['variant']
            requested_quantity = line['quantity']
            allocations = list(
                InventoryItem.objects.select_for_update()
                .sellable()
                .filter(variant=variant)
                .select_related('batch')
                .order_by('-batch__manufactured_on', '-batch_id')
            )
            if sum(row.quantity for row in allocations) < requested_quantity:
                raise serializers.ValidationError(
                    f'{variant} does not have enough sellable stock.'
                )

            unit_price = variant.price
            line_total = (unit_price * requested_quantity).quantize(Decimal('0.01'))
            subtotal += line_total

            remaining = requested_quantity
            for allocation in allocations:
                reserved = min(remaining, allocation.quantity)
                if not reserved:
                    continue
                allocation.quantity -= reserved
                allocation.save(update_fields=['quantity', 'updated_at'])
                reserved_total = (unit_price * reserved).quantize(Decimal('0.01'))
                computed_lines.append(
                    (variant, allocation.batch, reserved, unit_price, reserved_total)
                )
                remaining -= reserved
                if remaining == 0:
                    break

        # 2) Coupon discount (0 if none / not applicable).
        discount = Decimal('0.00')
        coupon_code = validated_data.get('coupon') or ''
        if coupon_code:
            discount = Coupon.objects.get(code=coupon_code).discount_for(subtotal)

        # 3) Shipping: free over the threshold, else a flat fee.
        shipping = Decimal('0.00') if subtotal >= FREE_SHIP_THRESHOLD else SHIPPING_FLAT

        total = (subtotal - discount + shipping).quantize(Decimal('0.01'))

        # 4) Persist the order + its frozen line items.
        order = Order.objects.create(
            customer=customer,
            payment_method=validated_data['payment_method'],
            ship_name=address['name'], ship_phone=address['phone'],
            ship_line=address['line'], ship_city=address['city'],
            ship_pincode=address['pincode'], ship_state=address['state'],
            subtotal=subtotal, discount=discount, shipping=shipping, total=total,
            coupon_code=coupon_code,
        )
        OrderItem.objects.bulk_create([
            OrderItem(order=order, variant=v, batch=b, quantity=q, unit_price=up, line_total=lt)
            for (v, b, q, up, lt) in computed_lines
        ])
        return order


# --- Order OUTPUT serializers (what we return) ------------------------------

class OrderItemReadSerializer(serializers.ModelSerializer):
    variant_sku = serializers.CharField(source='variant.sku', read_only=True)
    product_name = serializers.CharField(source='variant.product.name', read_only=True)
    form = serializers.CharField(source='variant.form', read_only=True)
    pack_size_grams = serializers.IntegerField(source='variant.pack_size_grams', read_only=True)
    lot_code = serializers.CharField(source='batch.batch_code', read_only=True, allow_null=True)

    class Meta:
        model = OrderItem
        fields = [
            'id', 'variant', 'variant_sku', 'product_name', 'form',
            'pack_size_grams', 'lot_code',
            'quantity', 'unit_price', 'line_total',
        ]


class OrderReadSerializer(serializers.ModelSerializer):
    items = OrderItemReadSerializer(many=True, read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    reserved_kg = serializers.SerializerMethodField()

    def get_reserved_kg(self, obj) -> str:
        grams = sum(item.variant.pack_size_grams * item.quantity for item in obj.items.all())
        return f'{Decimal(grams) / Decimal("1000"):.2f}'

    class Meta:
        model = Order
        fields = [
            'id', 'code', 'status', 'status_display', 'payment_method',
            'ship_name', 'ship_phone', 'ship_line', 'ship_city', 'ship_pincode',
            'ship_state', 'subtotal', 'discount', 'shipping', 'total',
            'coupon_code', 'reserved_kg', 'items', 'created_at',
        ]


class WholesaleQuoteSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = WholesaleQuote
        fields = [
            'id', 'business_name', 'contact_name', 'phone', 'email',
            'quantity_kg', 'product_form', 'status', 'status_display',
            'quote_value', 'expires_on', 'notes', 'created_at',
        ]
