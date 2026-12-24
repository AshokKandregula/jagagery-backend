"""Request and response shapes of the payment endpoints."""

from django.conf import settings
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .models import Payment, RazorpayEvent
from .paise import to_paise
from .webhooks import DUPLICATE


class RazorpayCheckoutSerializer(serializers.Serializer):
    """What a client passes to Razorpay's checkout window. `key_id` is public."""

    key_id = serializers.CharField()
    razorpay_order_id = serializers.CharField()
    amount_paise = serializers.IntegerField()
    currency = serializers.CharField()
    contact = serializers.CharField(
        required=False,
        help_text="The customer's phone number to fill in; left out unless the shop allows it.",
    )


class PaymentSerializer(serializers.ModelSerializer):
    """Read view of a payment."""

    checkout = serializers.SerializerMethodField(
        help_text='Set while the customer can pay online now; otherwise null.',
    )

    class Meta:
        model = Payment
        fields = [
            'id', 'order', 'provider', 'status', 'handling_fee',
            'amount', 'provider_ref', 'created_at', 'paid_at', 'checkout',
        ]

    @extend_schema_field(RazorpayCheckoutSerializer(allow_null=True))
    def get_checkout(self, obj):
        if not obj.can_be_paid_now:
            return None
        checkout = {
            'key_id': settings.RAZORPAY_KEY_ID,
            'razorpay_order_id': obj.razorpay_order_id,
            'amount_paise': to_paise(obj.amount),
            'currency': obj.currency,
        }
        if settings.RAZORPAY_SEND_PHONE:
            checkout['contact'] = obj.order.customer.phone
        return RazorpayCheckoutSerializer(checkout).data


class PaymentCreateSerializer(serializers.Serializer):
    """Body to start paying for an order: which order (COD flag comes from the order)."""

    order = serializers.IntegerField()


class PaymentConfirmSerializer(serializers.Serializer):
    """The proof Razorpay's checkout window hands to the client."""

    razorpay_payment_id = serializers.CharField(max_length=40)
    razorpay_signature = serializers.CharField(max_length=128)


class PaymentOptionsSerializer(serializers.Serializer):
    """Which ways to pay work right now. Cash on delivery always does."""

    is_online_available = serializers.BooleanField()


class PaymentErrorSerializer(serializers.Serializer):
    """Why a payment request was refused, fit to show to the customer."""

    detail = serializers.CharField()


class RazorpayEventOutcomeSerializer(serializers.Serializer):
    """What was done with a webhook delivery."""

    outcome = serializers.ChoiceField(choices=[*RazorpayEvent.Outcome.values, DUPLICATE])
