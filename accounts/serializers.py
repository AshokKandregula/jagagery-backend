"""Serializers for the accounts app.

Two of these are plain `Serializer`s (not `ModelSerializer`s) because they validate
INCOMING request bodies that don't map 1:1 to a single model — an OTP request is just
a phone number, an OTP verification is phone + code + consent flags.
"""

from rest_framework import serializers

from .models import Customer
from .phone import normalise_indian_mobile


class IndianMobileField(serializers.CharField):
    """A mobile number typed in any usual way; the rest of the code sees '+91' and ten digits."""

    def __init__(self, **kwargs):
        super().__init__(max_length=20, **kwargs)

    def to_internal_value(self, data):
        try:
            return normalise_indian_mobile(super().to_internal_value(data))
        except ValueError as exc:
            raise serializers.ValidationError(str(exc)) from exc


class OtpRequestSerializer(serializers.Serializer):
    """Body for 'send me a code': just the phone number."""

    phone = IndianMobileField()


class OtpSentSerializer(serializers.Serializer):
    """A code is on its way."""

    detail = serializers.CharField()
    expires_in = serializers.IntegerField(help_text='Seconds until the code stops working.')
    resend_in = serializers.IntegerField(help_text='Seconds until another code can be asked for.')


class OtpLimitErrorSerializer(serializers.Serializer):
    """No code was sent: a limit was reached."""

    detail = serializers.CharField()
    retry_after = serializers.IntegerField(help_text='Seconds until a code can be asked for.')


class SignInErrorSerializer(serializers.Serializer):
    """Why the request was refused. A bad field comes as `{"<field>": ["<message>"]}` instead."""

    detail = serializers.CharField(required=False)
    phone = serializers.ListField(child=serializers.CharField(), required=False)
    code = serializers.ListField(child=serializers.CharField(), required=False)
    consent_fulfilment = serializers.ListField(child=serializers.CharField(), required=False)
    consent_marketing = serializers.ListField(child=serializers.CharField(), required=False)


class OtpVerifySerializer(serializers.Serializer):
    """Body for 'here is my code': phone + code + the two consent flags."""

    phone = IndianMobileField()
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


class SignedInSerializer(serializers.Serializer):
    """The new session: the only answer that ever contains its token."""

    token = serializers.CharField()
    customer = CustomerSerializer()
