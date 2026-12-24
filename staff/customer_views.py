"""Customers for staff, read only.

  POST /api/staff/customers/search/  {search, sort, page}  -> a page of customers
  GET  /api/staff/customers/<id>/                          -> one customer
"""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Customer
from orders.models import Address

from .customers import SORT, customer_page, customer_record, with_totals
from .serializers import StaffDetailSerializer
from .views import StaffAuthMixin


class StaffCustomerSearchSerializer(serializers.Serializer):
    """What to look for."""

    search = serializers.CharField(
        max_length=120, required=False, allow_blank=True, default='',
        help_text='A part of a name, a phone or an order number. Empty lists everyone.',
    )
    sort = serializers.ChoiceField(choices=list(SORT), default='NEWEST')
    page = serializers.IntegerField(min_value=1, max_value=100_000, default=1)


class StaffCustomerRowSerializer(serializers.Serializer):
    """One customer in the list, without the full phone number."""

    id = serializers.IntegerField()
    name = serializers.CharField(help_text='Empty until the first order.')
    phone_last4 = serializers.CharField()
    city = serializers.CharField(help_text='Where the latest order went.')
    joined_at = serializers.DateTimeField()
    orders = serializers.IntegerField(help_text='Neither cancelled nor waiting for payment.')
    spent = serializers.DecimalField(
        max_digits=14, decimal_places=2,
        help_text='Paid online or in cash on delivery, not cancelled, minus refunds.',
    )
    last_order_at = serializers.DateTimeField(allow_null=True)


class StaffCustomerPageSerializer(serializers.Serializer):
    """One page of customers."""

    count = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    results = StaffCustomerRowSerializer(many=True)


class StaffCustomerSearchErrorSerializer(serializers.Serializer):
    """What is wrong with the question."""

    search = serializers.ListField(child=serializers.CharField(), required=False)
    sort = serializers.ListField(child=serializers.CharField(), required=False)
    page = serializers.ListField(child=serializers.CharField(), required=False)


class StaffCustomerConsentSerializer(serializers.Serializer):
    """The latest answer to one consent question."""

    purpose = serializers.CharField()
    purpose_display = serializers.CharField()
    granted = serializers.BooleanField()
    answered_at = serializers.DateTimeField()


class StaffCustomerTotalsSerializer(serializers.Serializer):
    """A customer in numbers."""

    orders = serializers.IntegerField()
    spent = serializers.DecimalField(max_digits=14, decimal_places=2)
    cancelled_orders = serializers.IntegerField()
    refunded = serializers.DecimalField(max_digits=14, decimal_places=2)


class StaffSavedAddressSerializer(serializers.ModelSerializer):
    """An address the customer keeps."""

    class Meta:
        model = Address
        fields = ['id', 'name', 'phone', 'line', 'city', 'pincode', 'state']


class StaffOrderAddressSerializer(serializers.Serializer):
    """An address an order went to."""

    name = serializers.CharField()
    phone = serializers.CharField()
    line = serializers.CharField()
    city = serializers.CharField()
    pincode = serializers.CharField()
    state = serializers.CharField()


class StaffCustomerOrderSerializer(serializers.Serializer):
    """One order of the customer."""

    id = serializers.IntegerField()
    code = serializers.CharField()
    created_at = serializers.DateTimeField()
    amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, help_text='What it costs, with any cash fee.',
    )
    payment_method_display = serializers.CharField()
    is_paid = serializers.BooleanField()
    status = serializers.CharField()
    status_display = serializers.CharField()


class StaffCustomerSerializer(serializers.Serializer):
    """Everything staff may see about one customer."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    phone = serializers.CharField()
    joined_at = serializers.DateTimeField()
    consents = StaffCustomerConsentSerializer(many=True)
    totals = StaffCustomerTotalsSerializer()
    saved_addresses = StaffSavedAddressSerializer(many=True)
    order_addresses = StaffOrderAddressSerializer(many=True)
    orders = StaffCustomerOrderSerializer(many=True)


class StaffCustomerSearchView(StaffAuthMixin, APIView):
    """The customer list."""

    # A POST that changes nothing: the search can be a phone number, and web servers write
    # the address of every request in their log.
    @extend_schema(
        request=StaffCustomerSearchSerializer,
        responses={
            200: StaffCustomerPageSerializer, 400: StaffCustomerSearchErrorSerializer,
            401: StaffDetailSerializer, 403: StaffDetailSerializer,
        },
    )
    def post(self, request):
        """Find customers by name, phone or order number. Changes nothing."""
        query = StaffCustomerSearchSerializer(data=request.data)
        query.is_valid(raise_exception=True)
        return Response(StaffCustomerPageSerializer(customer_page(**query.validated_data)).data)


class StaffCustomerView(StaffAuthMixin, APIView):
    """One customer."""

    @extend_schema(responses={
        200: StaffCustomerSerializer, 401: StaffDetailSerializer,
        403: StaffDetailSerializer, 404: StaffDetailSerializer,
    })
    def get(self, request, customer_id):
        """Show one customer with their orders, addresses and totals."""
        customer = get_object_or_404(with_totals(Customer.objects.all()), pk=customer_id)
        return Response(StaffCustomerSerializer(customer_record(customer)).data)
