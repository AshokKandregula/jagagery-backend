"""Serializers for staff signup, sign-in, and mill-console operations."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.validators import UniqueTogetherValidator, UniqueValidator

from catalog.models import (
    GST_RATE_MAX,
    GST_RATE_MIN,
    GST_RATE_RANGE_MESSAGE,
    Batch,
    InventoryItem,
    Product,
    ProductVariant,
)
from compliance.models import LabReport, LotOrigin, ProductionStep
from orders.cancellation import MILL_REASONS
from orders.models import Cancellation, Coupon, Order, WholesaleQuote
from orders.serializers import OrderReadSerializer, WholesaleQuoteSerializer
from payments.cancel import OrderMoney
from payments.models import Payment, PaymentAttempt, PaymentRefund
from payments.paise import from_paise
from payments.payment_state import CancelRefundState
from payments.refunds import is_not_ours_to_keep, next_to_refund, paid_the_order


User = get_user_model()


class StaffSignupSerializer(serializers.Serializer):
    """Validate and safely create the first mill-operator account."""

    first_name = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=254)
    username = serializers.CharField(
        max_length=150,
        validators=[
            UnicodeUsernameValidator(),
            UniqueValidator(
                queryset=User.objects.all(),
                message='A user with that username already exists.',
            ),
        ],
    )
    password = serializers.CharField(
        max_length=128,
        write_only=True,
        trim_whitespace=False,
        style={'input_type': 'password'},
    )
    password_confirm = serializers.CharField(
        max_length=128,
        write_only=True,
        trim_whitespace=False,
        style={'input_type': 'password'},
    )

    def validate(self, attrs):
        if attrs['password'] != attrs['password_confirm']:
            raise serializers.ValidationError({
                'password_confirm': ['Passwords do not match.'],
            })

        candidate = User(
            username=attrs['username'],
            email=attrs['email'],
            first_name=attrs['first_name'],
        )
        try:
            validate_password(attrs['password'], user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': exc.messages}) from exc
        return attrs

    def create(self, validated_data):
        password = validated_data.pop('password')
        validated_data.pop('password_confirm')
        return User.objects.create_user(
            password=password,
            is_staff=True,
            is_superuser=False,
            **validated_data,
        )


class StaffLoginSerializer(serializers.Serializer):
    """Validates the {username, password} a mill operator posts to sign in."""

    username = serializers.CharField()
    password = serializers.CharField(write_only=True, style={'input_type': 'password'})


class StaffUserSerializer(serializers.Serializer):
    """The shape of a staff user we return to the admin app (never the password)."""

    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.EmailField()
    first_name = serializers.CharField()
    is_staff = serializers.BooleanField()


class StaffAuthResponseSerializer(serializers.Serializer):
    """Shared success envelope returned by staff signup and sign-in."""

    token = serializers.CharField()
    user = StaffUserSerializer()


class StaffSignupErrorSerializer(serializers.Serializer):
    """Documented DRF field-error shape for invalid signup input."""

    first_name = serializers.ListField(child=serializers.CharField(), required=False)
    email = serializers.ListField(child=serializers.CharField(), required=False)
    username = serializers.ListField(child=serializers.CharField(), required=False)
    password = serializers.ListField(child=serializers.CharField(), required=False)
    password_confirm = serializers.ListField(child=serializers.CharField(), required=False)
    non_field_errors = serializers.ListField(child=serializers.CharField(), required=False)
    detail = serializers.CharField(required=False)


class StaffDetailSerializer(serializers.Serializer):
    """A single API detail message, used for closed registration and auth failures."""

    detail = serializers.CharField()


class StaffOrderStatusSerializer(serializers.Serializer):
    """Validates a status change. Only the `status` field may be set from the queue.

    `ChoiceField` rejects any value that is not one of the model's defined states, so a
    typo like 'TELEPORTED' is a clean 400 before any transition logic runs.
    """

    status = serializers.ChoiceField(choices=Order.Status.choices)


def _staff_name(user) -> str:
    return (user.first_name or user.username) if user else ''


class StaffOrderCancelSerializer(serializers.Serializer):
    """Why the mill cancels an order. Another reason needs a note that says which."""

    reason = serializers.ChoiceField(choices=[(r.value, r.label) for r in MILL_REASONS])
    note = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default='',
        help_text='Only staff see it.',
    )

    def validate(self, attrs):
        if attrs['reason'] == Cancellation.Reason.OTHER and not attrs['note']:
            raise serializers.ValidationError({'note': 'Say in a few words what the reason is.'})
        return attrs


class StaffCancellationSerializer(serializers.ModelSerializer):
    """Who cancelled an order, when and why."""

    cancelled_by_display = serializers.CharField(source='get_cancelled_by_display', read_only=True)
    staff_name = serializers.SerializerMethodField(help_text='Empty unless staff cancelled it.')
    reason_display = serializers.CharField(source='get_reason_display', read_only=True)
    cancelled_at = serializers.DateTimeField(source='created_at', read_only=True)

    class Meta:
        model = Cancellation
        fields = [
            'cancelled_by', 'cancelled_by_display', 'staff_name', 'reason', 'reason_display',
            'note', 'cancelled_at',
        ]

    def get_staff_name(self, obj) -> str:
        return _staff_name(obj.staff)


class StaffOrderSerializer(OrderReadSerializer):
    """An order as the mill sees it: with its cancel and what is still to be refunded."""

    cancellation = serializers.SerializerMethodField(
        help_text='Null for a live order and for one cancelled before this was recorded.',
    )
    refund_state = serializers.SerializerMethodField(
        help_text='Null while no online money has to go back.',
    )
    refund_state_display = serializers.SerializerMethodField()
    refund_due = serializers.SerializerMethodField(
        help_text='Rupees that have to go back and that Razorpay has not taken on yet.',
    )

    class Meta(OrderReadSerializer.Meta):
        fields = [
            *OrderReadSerializer.Meta.fields,
            'cancellation', 'refund_state', 'refund_state_display', 'refund_due',
        ]

    @staticmethod
    def _money(order):
        """The money that has to go back; None for an order that keeps its payment."""
        money = OrderMoney.of(order) if is_not_ours_to_keep(order) else None
        is_live_cash = money and order.status != Order.Status.CANCELLED and not money.received
        return None if is_live_cash else money

    @extend_schema_field(StaffCancellationSerializer(allow_null=True))
    def get_cancellation(self, obj):
        record = getattr(obj, 'cancellation', None)
        return StaffCancellationSerializer(record).data if record else None

    @extend_schema_field(serializers.ChoiceField(choices=CancelRefundState.choices, allow_null=True))
    def get_refund_state(self, obj):
        money = self._money(obj)
        return money.refund_state.value if money else None

    def get_refund_state_display(self, obj) -> str:
        money = self._money(obj)
        return money.refund_state.label if money else ''

    @extend_schema_field(serializers.DecimalField(max_digits=10, decimal_places=2))
    def get_refund_due(self, obj):
        money = self._money(obj)
        return str(money.not_taken_on) if money else '0.00'


class StaffRefundCreateSerializer(serializers.Serializer):
    """Ask for a refund. Leave `amount` out to refund everything that is left."""

    request_key = serializers.RegexField(
        r'^[A-Za-z0-9_-]+$', min_length=10, max_length=40,
        help_text='Your own unique key for this refund. Repeating it never refunds twice.',
    )
    amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal('0.01'), required=False,
        help_text='Rupees.',
    )
    reason = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default='',
    )


class StaffRefundSerializer(serializers.ModelSerializer):
    """One refund of an online payment."""

    amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    request_key = serializers.CharField(
        source='idempotency_key', read_only=True,
        help_text='Send the refund request again with it while the status is REQUESTED.',
    )
    requested_by_name = serializers.SerializerMethodField(
        help_text='Empty when no staff member asked for it.',
    )

    class Meta:
        model = PaymentRefund
        fields = [
            'id', 'amount', 'status', 'status_display', 'reason',
            'razorpay_refund_id', 'created_at', 'request_key', 'requested_by_name',
        ]

    def get_requested_by_name(self, obj) -> str:
        return _staff_name(obj.requested_by)


class StaffPaymentAttemptSerializer(serializers.ModelSerializer):
    """One try of the customer to pay online."""

    reference = serializers.CharField(source='razorpay_payment_id', read_only=True)
    amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = PaymentAttempt
        fields = [
            'reference', 'amount', 'status', 'status_display', 'method', 'error_code', 'created_at',
        ]


class StaffPaymentSerializer(serializers.ModelSerializer):
    """How an order is paid, every try and refund, and what can be refunded next."""

    provider_display = serializers.CharField(source='get_provider_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    reference = serializers.CharField(source='provider_ref', read_only=True)
    attempts = StaffPaymentAttemptSerializer(many=True, read_only=True)
    refunds = serializers.SerializerMethodField()
    refundable_amount = serializers.SerializerMethodField(
        help_text='The most one refund can send back now, in rupees.',
    )
    is_extra_payment = serializers.SerializerMethodField(
        help_text='True if that is not the payment that paid the order: refunding it '
                  'does not cancel the order.',
    )

    class Meta:
        model = Payment
        fields = [
            'provider', 'provider_display', 'status', 'status_display', 'amount', 'handling_fee',
            'paid_at', 'reference', 'attempts', 'refunds', 'refundable_amount', 'is_extra_payment',
        ]

    @extend_schema_field(StaffRefundSerializer(many=True))
    def get_refunds(self, obj):
        refunds = PaymentRefund.objects.filter(attempt__payment=obj).select_related('requested_by')
        return StaffRefundSerializer(refunds.order_by('created_at', 'id'), many=True).data

    @extend_schema_field(serializers.DecimalField(max_digits=10, decimal_places=2))
    def get_refundable_amount(self, obj):
        attempt = next_to_refund(obj.order)
        return str(from_paise(attempt.refundable_paise if attempt else 0))

    def get_is_extra_payment(self, obj) -> bool:
        attempt = next_to_refund(obj.order)
        return attempt is not None and not paid_the_order(attempt)


class StaffOrderDetailSerializer(StaffOrderSerializer):
    """One order as the mill sees it, with its payment."""

    payment = StaffPaymentSerializer(read_only=True, allow_null=True, default=None)

    class Meta(StaffOrderSerializer.Meta):
        fields = [*StaffOrderSerializer.Meta.fields, 'payment']


class StaffProductVariantCreateSerializer(serializers.ModelSerializer):
    """Validate one initial purchasable pack inside a new product."""

    sku = serializers.CharField(
        max_length=30, allow_blank=True, allow_null=True, required=False,
        help_text='Optional unique code; whitespace-only values are stored as null.',
        validators=[
            UniqueValidator(
                queryset=ProductVariant.objects.all(),
                message='This SKU is already used.',
            ),
        ],
    )
    form = serializers.ChoiceField(choices=ProductVariant.Form.choices)
    pack_size_grams = serializers.IntegerField(
        min_value=1,
        max_value=2147483647,
        help_text='Whole grams from 1 to the database integer limit.',
    )
    price = serializers.DecimalField(
        max_digits=8, decimal_places=2, min_value=Decimal('0.01'),
        help_text='Positive selling price with at most two decimal places.',
    )
    mrp = serializers.DecimalField(
        max_digits=8, decimal_places=2, min_value=Decimal('0.01'),
        help_text='Positive MRP with at most two decimals; must be at least price.',
    )

    class Meta:
        model = ProductVariant
        fields = ['sku', 'form', 'pack_size_grams', 'price', 'mrp', 'is_sample']

    def validate_sku(self, value):
        """Store an omitted or whitespace-only optional SKU consistently as NULL."""
        if value is None:
            return None
        return value.strip() or None

    def validate(self, attrs):
        if attrs['mrp'] < attrs['price']:
            raise serializers.ValidationError({
                'mrp': ['Must be greater than or equal to price.'],
            })
        return attrs


def gst_rate_field(**kwargs):
    """A GST percentage input: 0–28, with one message whichever limit is broken."""
    return serializers.DecimalField(
        max_digits=4, decimal_places=2,
        min_value=GST_RATE_MIN, max_value=GST_RATE_MAX,
        error_messages={
            'min_value': GST_RATE_RANGE_MESSAGE,
            'max_value': GST_RATE_RANGE_MESSAGE,
            'max_digits': GST_RATE_RANGE_MESSAGE,
            'max_whole_digits': GST_RATE_RANGE_MESSAGE,
        },
        help_text='GST charged on top of the price, as a percentage from 0 to 28.',
        **kwargs,
    )


class StaffProductGstRateSerializer(serializers.Serializer):
    """The only thing the gst-rate action accepts: the new rate."""

    gst_rate = gst_rate_field()


class StaffProductGstRateErrorSerializer(serializers.Serializer):
    """Document the 400 body of the gst-rate action: messages for the one field."""

    gst_rate = serializers.ListField(child=serializers.CharField(), required=False)


class StaffProductCreateSerializer(serializers.ModelSerializer):
    """Create a draft product and its required initial variants as one payload."""

    jaggery_type = serializers.ChoiceField(choices=Product.JaggeryType.choices)
    # Optional: a product created without a rate gets the model default (5%).
    gst_rate = gst_rate_field(required=False)
    variants = StaffProductVariantCreateSerializer(
        many=True,
        allow_empty=False,
        min_length=1,
        max_length=100,
        help_text='Between 1 and 100 initial purchasable variants.',
    )

    class Meta:
        model = Product
        fields = ['name', 'jaggery_type', 'subtitle', 'description', 'gst_rate', 'variants']

    def validate_variants(self, variants):
        """UniqueValidator checks the DB; this also catches repeats in one request."""
        seen = set()
        errors = [{} for _ in variants]
        has_errors = False
        for index, variant in enumerate(variants):
            sku = variant.get('sku')
            if sku is not None and sku in seen:
                errors[index]['sku'] = ['Each provided SKU must be unique.']
                has_errors = True
            if sku is not None:
                seen.add(sku)
        if has_errors:
            raise serializers.ValidationError(errors)
        return variants

    def create(self, validated_data):
        variants = validated_data.pop('variants')
        # Publication is intentionally not a writable field in this serializer.
        product = Product.objects.create(is_published=False, **validated_data)
        for variant in variants:
            ProductVariant.objects.create(product=product, **variant)
        return product


class StaffProductVariantCreateErrorSerializer(serializers.Serializer):
    """Document the indexed DRF errors returned for one submitted variant."""

    sku = serializers.ListField(child=serializers.CharField(), required=False)
    form = serializers.ListField(child=serializers.CharField(), required=False)
    pack_size_grams = serializers.ListField(child=serializers.CharField(), required=False)
    price = serializers.ListField(child=serializers.CharField(), required=False)
    mrp = serializers.ListField(child=serializers.CharField(), required=False)
    is_sample = serializers.ListField(child=serializers.CharField(), required=False)
    non_field_errors = serializers.ListField(child=serializers.CharField(), required=False)


class StaffProductCreateErrorSerializer(serializers.Serializer):
    """Document product fields plus the ordered nested variant-error list."""

    name = serializers.ListField(child=serializers.CharField(), required=False)
    jaggery_type = serializers.ListField(child=serializers.CharField(), required=False)
    subtitle = serializers.ListField(child=serializers.CharField(), required=False)
    description = serializers.ListField(child=serializers.CharField(), required=False)
    gst_rate = serializers.ListField(child=serializers.CharField(), required=False)
    variants = StaffProductVariantCreateErrorSerializer(
        many=True,
        required=False,
        help_text='Errors use the same zero-based order as submitted variants.',
    )
    non_field_errors = serializers.ListField(child=serializers.CharField(), required=False)


class StaffBatchSerializer(serializers.ModelSerializer):
    """A produced lot. Staff can create batches and read the computed is_expired flag."""

    pressed_kg = serializers.DecimalField(
        max_digits=9, decimal_places=2, min_value=Decimal('0.00'),
    )
    remaining_kg = serializers.DecimalField(
        max_digits=9, decimal_places=2, min_value=Decimal('0.00'),
    )
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = Batch
        fields = [
            'id', 'batch_code', 'manufactured_on', 'expires_on',
            'purity_note', 'pressed_kg',
            'remaining_kg', 'status', 'is_expired',
        ]

    def validate(self, attrs):
        manufactured_on = attrs.get(
            'manufactured_on', getattr(self.instance, 'manufactured_on', None),
        )
        expires_on = attrs.get('expires_on', getattr(self.instance, 'expires_on', None))
        pressed_kg = attrs.get('pressed_kg', getattr(self.instance, 'pressed_kg', None))
        remaining_kg = attrs.get(
            'remaining_kg', getattr(self.instance, 'remaining_kg', None),
        )
        errors = {}
        if manufactured_on and expires_on and expires_on < manufactured_on:
            errors['expires_on'] = ['Must be on or after the manufacture date.']
        if (
            pressed_kg is not None
            and remaining_kg is not None
            and remaining_kg > pressed_kg
        ):
            errors['remaining_kg'] = ['Cannot exceed the lot production quantity.']
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class StaffInventorySerializer(serializers.ModelSerializer):
    """How much of a variant sits in a batch. Staff create rows and adjust `quantity`."""

    variant_label = serializers.SerializerMethodField()
    batch_code = serializers.CharField(source='batch.batch_code', read_only=True)
    product_name = serializers.CharField(source='variant.product.name', read_only=True)
    sku = serializers.CharField(source='variant.sku', read_only=True, allow_null=True)
    form = serializers.CharField(source='variant.form', read_only=True)
    pack_size_grams = serializers.IntegerField(
        source='variant.pack_size_grams', read_only=True,
    )
    allocated_kg = serializers.DecimalField(
        max_digits=12, decimal_places=3, read_only=True,
    )
    is_sellable = serializers.BooleanField(read_only=True)
    quantity = serializers.IntegerField(min_value=0)

    class Meta:
        model = InventoryItem
        fields = [
            'id', 'variant', 'variant_label', 'batch', 'batch_code',
            'product_name', 'sku', 'form', 'pack_size_grams',
            'quantity', 'allocated_kg', 'is_sellable', 'updated_at',
        ]
        validators = [
            UniqueTogetherValidator(
                queryset=InventoryItem.objects.all(),
                fields=['variant', 'batch'],
                message='This allocation already exists; adjust the existing allocation.',
            ),
        ]

    def get_variant_label(self, obj) -> str:
        return str(obj.variant)

    def validate(self, attrs):
        variant = attrs.get('variant', getattr(self.instance, 'variant', None))
        batch = attrs.get('batch', getattr(self.instance, 'batch', None))
        quantity = attrs.get('quantity', getattr(self.instance, 'quantity', 0))
        errors = {}

        same_relationship = bool(
            self.instance
            and variant == self.instance.variant
            and batch == self.instance.batch
        )
        is_reduction = bool(
            same_relationship and quantity < self.instance.quantity
        )

        if variant and not variant.is_active and not is_reduction:
            errors['variant'] = ['Select an active product variant.']
        if batch and batch.status != Batch.Status.OPEN and not is_reduction:
            errors['batch'] = ['Select an open lot.']
        if batch and batch.expires_on < timezone.localdate() and not is_reduction:
            errors['batch'] = ['Select a lot that has not expired.']

        if variant and batch and quantity is not None:
            other_allocated_kg = sum(
                (
                    Decimal(row.variant.pack_size_grams * row.quantity)
                    / Decimal('1000')
                )
                for row in (
                    InventoryItem.objects.filter(batch=batch)
                    .exclude(pk=getattr(self.instance, 'pk', None))
                    .select_related('variant')
                )
            )
            proposed_kg = (
                Decimal(variant.pack_size_grams * quantity) / Decimal('1000')
            )
            proposed_total_kg = other_allocated_kg + proposed_kg
            current_total_kg = proposed_total_kg
            if self.instance and same_relationship:
                current_total_kg = other_allocated_kg + self.instance.allocated_kg
            if (
                proposed_total_kg > batch.pressed_kg
                and proposed_total_kg >= current_total_kg
            ):
                errors['quantity'] = [
                    'Allocated pack weight cannot exceed the lot production quantity.'
                ]

        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class StaffLabReportSerializer(serializers.ModelSerializer):
    """Optional lab evidence; clearance does not control commerce sellability."""

    batch_code = serializers.CharField(source='batch.batch_code', read_only=True)
    sulphur_label = serializers.CharField(read_only=True)

    class Meta:
        model = LabReport
        fields = [
            'id', 'batch', 'batch_code', 'lab_name', 'report_date',
            'sulphur_detected', 'sulphur_label', 'moisture_pct',
            'best_before', 'fssai_licence', 'is_cleared',
        ]

    def validate(self, attrs):
        sulphur_detected = attrs.get(
            'sulphur_detected', getattr(self.instance, 'sulphur_detected', False),
        )
        is_cleared = attrs.get(
            'is_cleared', getattr(self.instance, 'is_cleared', False),
        )
        if sulphur_detected and is_cleared:
            raise serializers.ValidationError({
                'is_cleared': ['A sulphur-positive report cannot be marked cleared.'],
            })
        return attrs


class StaffLotOriginSerializer(serializers.ModelSerializer):
    """Provenance facts printed on the Certificate of Origin."""

    class Meta:
        model = LotOrigin
        fields = ['id', 'batch', 'mill', 'farms']


class StaffProductionStepSerializer(serializers.ModelSerializer):
    """One stop in the lot's making (the cane -> block log)."""

    class Meta:
        model = ProductionStep
        fields = ['id', 'batch', 'label', 'detail', 'happened_on']


class StaffLotAllocationReadSerializer(serializers.Serializer):
    sku = serializers.CharField(allow_null=True)
    product_name = serializers.CharField()
    form = serializers.CharField()
    pack_size_grams = serializers.IntegerField()
    packs = serializers.IntegerField()
    allocated_kg = serializers.DecimalField(max_digits=12, decimal_places=3)
    is_sellable = serializers.BooleanField()


class StaffLotRecordSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    status = serializers.CharField()
    pressed_on = serializers.DateField()
    best_before = serializers.DateField()
    pressed_kg = serializers.DecimalField(max_digits=9, decimal_places=2)
    remaining_kg = serializers.DecimalField(max_digits=9, decimal_places=2)
    percent_left = serializers.FloatField()
    purity_note = serializers.CharField(allow_blank=True)
    lab = StaffLabReportSerializer(allow_null=True)
    origin = StaffLotOriginSerializer(allow_null=True)
    production_log = StaffProductionStepSerializer(many=True)
    allocations = StaffLotAllocationReadSerializer(many=True)


class StaffDashboardOrdersTodaySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    paid = serializers.IntegerField()
    cod = serializers.IntegerField()


class StaffDashboardOpenLotSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    product_names = serializers.ListField(child=serializers.CharField())
    pressed_kg = serializers.DecimalField(max_digits=9, decimal_places=2)
    remaining_kg = serializers.DecimalField(max_digits=9, decimal_places=2)
    percent_left = serializers.FloatField()


class StaffDashboardQueueSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    code = serializers.CharField()
    customer_name = serializers.CharField()
    items = serializers.IntegerField()
    items_summary = serializers.CharField(allow_blank=True)
    value = serializers.DecimalField(max_digits=10, decimal_places=2)
    status = serializers.CharField()
    status_display = serializers.CharField()


class StaffDashboardAlertSerializer(serializers.Serializer):
    kind = serializers.CharField()
    message = serializers.CharField()
    resource_id = serializers.IntegerField(required=False)


class StaffDashboardSerializer(serializers.Serializer):
    orders_today = StaffDashboardOrdersTodaySerializer()
    revenue_today = serializers.DecimalField(max_digits=12, decimal_places=2)
    open_lot = StaffDashboardOpenLotSerializer(allow_null=True)
    low_stock_skus = serializers.IntegerField()
    near_expiry_lots = serializers.IntegerField()
    unallocated_lots = serializers.IntegerField()
    queue = StaffDashboardQueueSerializer(many=True)
    alerts = StaffDashboardAlertSerializer(many=True)


class StaffCouponSerializer(serializers.ModelSerializer):
    """A discount code (percentage OR flat amount off, with a minimum subtotal)."""

    class Meta:
        model = Coupon
        fields = [
            'id', 'code', 'percent_off', 'amount_off', 'min_subtotal', 'is_active',
            'is_public',
        ]


class StaffWholesaleQuoteSerializer(WholesaleQuoteSerializer):
    """Staff may update commercial fields that public enquiry creation leaves blank."""

    class Meta(WholesaleQuoteSerializer.Meta):
        model = WholesaleQuote
