"""Serializers for the accounts app.

Two of these are plain `Serializer`s (not `ModelSerializer`s) because they validate
INCOMING request bodies that don't map 1:1 to a single model — an OTP request is just
a phone number, an OTP verification is phone + code + consent flags.
"""

from rest_framework import serializers

from .models import Customer


class OtpRequestSerializer(serializers.Serializer):
    """Body for 'send me a code': just the phone number."""

    phone = serializers.CharField(max_length=20)


class OtpVerifySerializer(serializers.Serializer):
    """Body for 'here is my code': phone + code + the two consent flags."""

    phone = serializers.CharField(max_length=20)
    code = serializers.CharField(max_length=6)
    # DPDP fulfilment consent — required True to create an account/place orders.
    consent_fulfilment = serializers.BooleanField()
    # Marketing is a SEPARATE opt-in; defaults to False if the box is left unchecked.
    consent_marketing = serializers.BooleanField(required=False, default=False)


class CustomerSerializer(serializers.ModelSerializer):
    """Public view of a customer (never exposes tokens or consent internals)."""

    class Meta:
        model = Customer
        fields = ['id', 'phone', 'name']
