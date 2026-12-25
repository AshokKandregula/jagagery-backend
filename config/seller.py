"""Facts about the shop that a customer may read, all from settings. '' means not given."""

from django.conf import settings
from rest_framework import serializers


class SellerSerializer(serializers.Serializer):
    """Who packs the goods and how to reach the shop. An empty text is a fact not given yet."""

    packer_name = serializers.CharField(allow_blank=True)
    packer_address = serializers.CharField(allow_blank=True)
    customer_care_phone = serializers.CharField(allow_blank=True)
    customer_care_email = serializers.CharField(allow_blank=True)
    fssai_licence = serializers.CharField(allow_blank=True)


def seller_facts() -> dict:
    return {
        'packer_name': settings.PACKER_NAME,
        'packer_address': settings.PACKER_ADDRESS,
        'customer_care_phone': settings.CUSTOMER_CARE_PHONE,
        'customer_care_email': settings.CUSTOMER_CARE_EMAIL,
        'fssai_licence': settings.FSSAI_LICENCE,
    }
