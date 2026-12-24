"""What a customer sees of their past orders: the list, and how one order is paid.

It lives here because a row needs the order and its payment, and `orders` does not know
about payments. Everything is read-only.
"""

from decimal import Decimal

from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomerTokenAuthentication
from catalog.models import ProductVariant
from orders.models import Order

from .models import COD_HANDLING_FEE, Payment, PaymentRefund
from .payment_state import PaymentState, RefundState, payment_state
from .serializers import PaymentErrorSerializer

PAGE_SIZE = 10


class OrderCost:
    """What an order costs its customer, and whether that is paid."""

    def __init__(self, order: Order):
        payment = getattr(order, 'payment', None)
        is_cash = order.payment_method == Order.PaymentMethod.COD
        if payment is not None:
            self.handling_fee, self.amount = payment.handling_fee, payment.amount
        else:
            # Its payment was never started: what starting it would ask for.
            self.handling_fee = COD_HANDLING_FEE if is_cash else Decimal('0.00')
            self.amount = order.total + self.handling_fee
        self.paid_at = payment.paid_at if payment else None
        self.reference = payment.provider_ref if payment else ''
        self.state = payment_state(
            is_paid=payment is not None and payment.status == Payment.Status.PAID,
            is_cash=is_cash,
            order_status=order.status,
            is_awaiting_payment=order.payment_due_at is not None,
            amount=self.amount,
        )


class OrderHistoryProductSerializer(serializers.Serializer):
    name = serializers.CharField()
    form = serializers.ChoiceField(choices=ProductVariant.Form.choices)
    form_display = serializers.CharField()
    pack_size_grams = serializers.IntegerField()
    quantity = serializers.IntegerField()


class OrderHistoryRowSerializer(serializers.ModelSerializer):
    """One past order. `amount` is what the customer pays, the cash fee included."""

    status_display = serializers.CharField(source='status_label', read_only=True)
    payment_state = serializers.ChoiceField(source='cost.state', choices=PaymentState.choices)
    payment_state_display = serializers.CharField(source='cost.state.label')
    amount = serializers.DecimalField(source='cost.amount', max_digits=10, decimal_places=2)
    products = OrderHistoryProductSerializer(many=True)

    class Meta:
        model = Order
        fields = [
            'id', 'code', 'created_at', 'status', 'status_display', 'payment_due_at',
            'payment_state', 'payment_state_display', 'amount', 'products',
        ]
        read_only_fields = fields


class OrderHistoryPageSerializer(serializers.Serializer):
    results = OrderHistoryRowSerializer(many=True)
    next_before = serializers.IntegerField(
        allow_null=True, help_text='Send it as `before` for the older orders; null on the last page.',
    )


class OrderRefundSerializer(serializers.Serializer):
    """Money going back to the customer. The staff's reason is not shown."""

    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    status = serializers.ChoiceField(source='state', choices=RefundState.choices)
    status_display = serializers.CharField(source='state.label')
    created_at = serializers.DateTimeField()


class OrderPaymentSerializer(serializers.Serializer):
    """How one order is paid. `amount` is the order total plus the handling fee."""

    state = serializers.ChoiceField(choices=PaymentState.choices)
    state_display = serializers.CharField(source='state.label')
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    handling_fee = serializers.DecimalField(max_digits=8, decimal_places=2)
    paid_at = serializers.DateTimeField(allow_null=True)
    reference = serializers.CharField(allow_blank=True)
    refunds = OrderRefundSerializer(many=True)


def bought_products(order):
    """The order's products; one packed from several lots is still one product."""
    products = {}
    for item in order.items.all():
        variant = item.variant
        product = products.setdefault(variant.pk, {
            'name': variant.product.name, 'form': variant.form,
            'form_display': variant.get_form_display(),
            'pack_size_grams': variant.pack_size_grams, 'quantity': 0,
        })
        product['quantity'] += item.quantity
    return list(products.values())


class OrderHistoryView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[OpenApiParameter('before', int, description='Only orders older than this id.')],
        responses={200: OrderHistoryPageSerializer, 401: PaymentErrorSerializer},
    )
    def get(self, request):
        """Your own orders, newest first, a page at a time."""
        orders = (
            Order.objects.filter(customer=request.user).order_by('-id')
            .select_related('payment').prefetch_related('items__variant__product')
        )
        before = request.query_params.get('before', '')
        if before.isdecimal():
            orders = orders.filter(id__lt=int(before))
        # One more than a page shows whether there is a next one.
        found = list(orders[:PAGE_SIZE + 1])
        page = found[:PAGE_SIZE]
        for order in page:
            order.cost = OrderCost(order)
            order.products = bought_products(order)
        return Response(OrderHistoryPageSerializer({
            'results': page,
            'next_before': page[-1].id if len(found) > PAGE_SIZE else None,
        }).data)


class OrderPaymentView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={
        200: OrderPaymentSerializer, 401: PaymentErrorSerializer, 404: PaymentErrorSerializer,
    })
    def get(self, request, order_id):
        """How one of your own orders is paid, with its fee and refunds."""
        order = (
            Order.objects.filter(id=order_id, customer=request.user)
            .select_related('payment').first()
        )
        if order is None:
            return Response({'detail': 'Order not found.'}, status=404)
        cost = OrderCost(order)
        # A failed refund is not money given back: staff see it as an alert and send it again.
        cost.refunds = list(
            PaymentRefund.objects.not_failed().filter(attempt__payment__order=order)
            .order_by('created_at', 'id')
        )
        for refund in cost.refunds:
            is_back = refund.status == PaymentRefund.Status.PROCESSED
            refund.state = RefundState.SENT_BACK if is_back else RefundState.ON_ITS_WAY
        return Response(OrderPaymentSerializer(cost).data)
