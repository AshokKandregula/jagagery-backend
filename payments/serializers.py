from rest_framework import serializers

from .models import Payment


class PaymentSerializer(serializers.ModelSerializer):
    """Read view of a payment."""

    class Meta:
        model = Payment
        fields = [
            'id', 'order', 'provider', 'status', 'handling_fee',
            'amount', 'provider_ref', 'created_at', 'paid_at',
        ]


class PaymentCreateSerializer(serializers.Serializer):
    """Body to start paying for an order: which order (COD flag comes from the order)."""

    order = serializers.IntegerField()
