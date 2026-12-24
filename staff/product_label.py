"""Label facts of one product, entered by staff.

  GET /api/staff/products/{id}/label/  -> what is recorded
  PUT /api/staff/products/{id}/label/  -> replace it
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import OrganicCertificate, Product
from catalog.organic import EXPIRED_MESSAGE, NOT_CERTIFIED_MESSAGE
from catalog.serializers import OrganicCertificateSerializer

from .serializers import StaffDetailSerializer
from .views import StaffAuthMixin


class StaffProductLabelSerializer(serializers.ModelSerializer):
    """The label facts of a product. Send `organic_certificate: null` to remove it."""

    country_of_origin = serializers.CharField(max_length=60, allow_blank=True)
    organic_certificate = OrganicCertificateSerializer(allow_null=True)
    problem = serializers.SerializerMethodField(
        help_text='What is wrong with these facts, in words for staff; empty if nothing.',
    )

    class Meta:
        model = Product
        fields = ['country_of_origin', 'organic_certificate', 'problem']

    def get_problem(self, obj) -> str:
        if obj.claims_organic_without_proof:
            return NOT_CERTIFIED_MESSAGE
        has_certificate = getattr(obj, 'organic_certificate', None) is not None
        return EXPIRED_MESSAGE if has_certificate and not obj.valid_organic_certificate else ''

    def update(self, product, validated_data):
        certificate = validated_data.pop('organic_certificate')
        for name, value in validated_data.items():
            setattr(product, name, value)
        product.save(update_fields=[*validated_data, 'updated_at'])
        if certificate is None:
            OrganicCertificate.objects.filter(product=product).delete()
        else:
            OrganicCertificate.objects.update_or_create(product=product, defaults=certificate)
        product.refresh_from_db()
        return product


class StaffProductLabelErrorSerializer(serializers.Serializer):
    """The 400 body: messages per field."""

    country_of_origin = serializers.ListField(child=serializers.CharField(), required=False)
    organic_certificate = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()), required=False,
    )


class StaffProductLabelView(StaffAuthMixin, APIView):
    """Read or replace the label facts of one product, a draft included."""

    def get_product(self, product_id):
        products = Product.objects.select_related('organic_certificate')
        return get_object_or_404(products, pk=product_id)

    @extend_schema(responses={
        200: StaffProductLabelSerializer, 401: StaffDetailSerializer,
        403: StaffDetailSerializer, 404: StaffDetailSerializer,
    })
    def get(self, request, product_id):
        return Response(StaffProductLabelSerializer(self.get_product(product_id)).data)

    @extend_schema(request=StaffProductLabelSerializer, responses={
        200: StaffProductLabelSerializer, 400: StaffProductLabelErrorSerializer,
        401: StaffDetailSerializer, 403: StaffDetailSerializer, 404: StaffDetailSerializer,
    })
    @transaction.atomic
    def put(self, request, product_id):
        serializer = StaffProductLabelSerializer(self.get_product(product_id), data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(StaffProductLabelSerializer(serializer.save()).data)
