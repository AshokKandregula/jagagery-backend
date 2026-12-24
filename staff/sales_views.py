"""The staff sales page.

  GET /api/staff/sales/         -> the totals of a period, next to the period before
  GET /api/staff/sales/orders/  -> the orders behind one of its numbers
"""

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from orders.models import Order

from .periods import Period, default_group, period_of
from .sales import PAYMENT_TYPES, orders_behind, sales_report
from .serializers import StaffDetailSerializer
from .views import StaffAuthMixin

MOST_DAYS = 366
FIRST_YEAR, LAST_YEAR = 2020, 2100   # the shop is younger, and no date sum can overflow
NUMBERS = [
    'TOTAL', 'ORDERS', *PAYMENT_TYPES, 'REFUNDS', 'CASH_TO_COLLECT', 'CASH_UNDATED',
    'OUTSIDE_PAID', 'OUTSIDE_GIVEN_BACK', 'CUSTOMERS', 'NEW_CUSTOMERS', *Order.Status.values,
]


def money_field(**kwargs):
    return serializers.DecimalField(max_digits=14, decimal_places=2, **kwargs)


def check_dates(first_day, last_day):
    if first_day.year < FIRST_YEAR or last_day.year > LAST_YEAR:
        raise serializers.ValidationError({
            'first_day': [f'Choose dates from {FIRST_YEAR} to {LAST_YEAR}.'],
        })
    if last_day < first_day:
        raise serializers.ValidationError({
            'last_day': ['Must be on or after the first day.'],
        })
    if Period(first_day, last_day).days > MOST_DAYS:
        raise serializers.ValidationError({'last_day': [f'Choose at most {MOST_DAYS} days.']})


class StaffSalesQuerySerializer(serializers.Serializer):
    """Which period to add up."""

    period = serializers.ChoiceField(
        choices=['today', 'week', 'month', 'custom'], default='today',
        help_text='A week starts on Monday. `custom` needs both dates.',
    )
    first_day = serializers.DateField(required=False)
    last_day = serializers.DateField(required=False, help_text='At most 366 days in all.')
    group = serializers.ChoiceField(
        choices=['day', 'week', 'month'], required=False,
        help_text='What one bar of the chart covers. Chosen by the length when left out.',
    )

    def validate(self, attrs):
        if attrs['period'] != 'custom':
            return attrs
        if 'first_day' not in attrs or 'last_day' not in attrs:
            raise serializers.ValidationError({'first_day': ['Choose both dates.']})
        check_dates(attrs['first_day'], attrs['last_day'])
        return attrs


class StaffSalesOrdersQuerySerializer(serializers.Serializer):
    """Which number of the page to open."""

    first_day = serializers.DateField()
    last_day = serializers.DateField()
    set = serializers.ChoiceField(
        choices=NUMBERS, help_text='CASH_UNDATED does not look at the dates.',
    )

    def validate(self, attrs):
        check_dates(attrs['first_day'], attrs['last_day'])
        return attrs


class StaffSalesSummarySerializer(serializers.Serializer):
    """The headline numbers of one period."""

    first_day = serializers.DateField()
    last_day = serializers.DateField()
    total_sales = money_field(
        help_text='What customers paid, with GST and shipping, minus refunds.',
    )
    orders = serializers.IntegerField()
    average_order = money_field(help_text='Before refunds, which can belong to older orders.')
    gst = money_field(help_text='GST charged on these orders, before refunds.')
    customers = serializers.IntegerField()
    new_customers = serializers.IntegerField()


class StaffSalesAmountSerializer(serializers.Serializer):
    """How many, and how much. For refunds `orders` counts the refunds."""

    orders = serializers.IntegerField()
    amount = money_field()


class StaffSalesPaymentTypeSerializer(StaffSalesAmountSerializer):
    """Sales paid one way."""

    type = serializers.CharField(help_text=', '.join(PAYMENT_TYPES))


class StaffSalesOutsideSerializer(serializers.Serializer):
    """Money Razorpay handled that is not in sales: orders cancelled later, or paid twice."""

    paid = StaffSalesAmountSerializer()
    given_back = StaffSalesAmountSerializer()


class StaffSalesBarSerializer(StaffSalesAmountSerializer):
    """One bar of the chart; refunds are taken off."""

    first_day = serializers.DateField()
    last_day = serializers.DateField()


class StaffSalesStatusSerializer(serializers.Serializer):
    """Orders placed in the period that are in one status now."""

    status = serializers.CharField()
    status_display = serializers.CharField()
    orders = serializers.IntegerField()


class StaffSalesSerializer(serializers.Serializer):
    """The sales page. The payment types minus the refunds are the total sales."""

    group = serializers.CharField()
    current = StaffSalesSummarySerializer()
    previous = StaffSalesSummarySerializer()
    payment_types = StaffSalesPaymentTypeSerializer(many=True)
    refunds = StaffSalesAmountSerializer()
    cash_to_collect = StaffSalesAmountSerializer()
    outside_sales = StaffSalesOutsideSerializer()
    undated_cash = StaffSalesAmountSerializer()
    chart = StaffSalesBarSerializer(many=True)
    statuses = StaffSalesStatusSerializer(many=True)


class StaffSalesOrderSerializer(serializers.Serializer):
    """One order, or one refund, behind a number."""

    order = serializers.IntegerField()
    code = serializers.CharField()
    customer_name = serializers.CharField()
    happened_at = serializers.DateTimeField()
    kind = serializers.CharField(help_text='SALE, REFUND, TO_COLLECT, OUTSIDE or PLACED')
    status = serializers.CharField()
    status_display = serializers.CharField()
    amount = money_field()


class StaffSalesOrdersSerializer(serializers.Serializer):
    """The rows behind one number: the newest 500, with the count and amount of all."""

    count = serializers.IntegerField()
    amount = money_field()
    rows = StaffSalesOrderSerializer(many=True)


class StaffSalesErrorSerializer(serializers.Serializer):
    """What is wrong with the question."""

    period = serializers.ListField(child=serializers.CharField(), required=False)
    first_day = serializers.ListField(child=serializers.CharField(), required=False)
    last_day = serializers.ListField(child=serializers.CharField(), required=False)
    group = serializers.ListField(child=serializers.CharField(), required=False)
    set = serializers.ListField(child=serializers.CharField(), required=False)


REFUSALS = {
    400: StaffSalesErrorSerializer, 401: StaffDetailSerializer, 403: StaffDetailSerializer,
}


class StaffSalesView(StaffAuthMixin, APIView):
    """Sales of a period for the sales page."""

    @extend_schema(
        parameters=[StaffSalesQuerySerializer], responses={200: StaffSalesSerializer, **REFUSALS},
    )
    def get(self, request):
        """Add up the sales of a period in Indian days, next to the period before."""
        query = StaffSalesQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        asked = query.validated_data
        if asked['period'] == 'custom':
            period = Period(asked['first_day'], asked['last_day'])
        else:
            period = period_of(asked['period'], timezone.localdate())
        group = asked.get('group') or default_group(period)
        return Response(StaffSalesSerializer(sales_report(asked['period'], period, group)).data)


class StaffSalesOrdersView(StaffAuthMixin, APIView):
    """The orders behind one number of the sales page."""

    @extend_schema(
        parameters=[StaffSalesOrdersQuerySerializer],
        responses={200: StaffSalesOrdersSerializer, **REFUSALS},
    )
    def get(self, request):
        """List the orders behind one number of the sales page, newest first."""
        query = StaffSalesOrdersQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        asked = query.validated_data
        period = Period(asked['first_day'], asked['last_day'])
        return Response(StaffSalesOrdersSerializer(orders_behind(asked['set'], period)).data)
