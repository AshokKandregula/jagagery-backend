"""What a customer sees of their past orders: the list, and how one order is paid.

It lives here because a row needs the order and its payment, and `orders` does not know
about payments. Everything is read-only; `order_changes.py` holds what a customer can change.

  GET /api/order-history/            -> your own orders, a page at a time
  GET /api/orders/{order_id}/payment/ -> how one of them is paid
"""

from django.db.models import Prefetch
from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_field
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomerTokenAuthentication
from catalog.models import ProductVariant
from orders.models import Order, OrderItem

from .ledger import REAL_REFUNDS
from .models import (
    COD_HANDLING_FEE,
    Payment,
    PaymentAttempt,
    PaymentRefund,
    handling_fee_for,
    may_be_paid,
    may_switch_to_cash,
)
from .payment_state import PaymentState, RefundState, payment_state
from .serializers import PaymentErrorSerializer

PAGE_SIZE = 10
LONGEST_ID = 18   # digits; a longer marker is damaged and is ignored


class OrderCost:
    """What an order costs its customer, and whether that is paid."""

    def __init__(self, order: Order):
        payment = getattr(order, 'payment', None)
        if payment is not None:
            self.handling_fee, self.amount = payment.handling_fee, payment.amount
        else:
            # Its payment was never started: what starting it would ask for.
            self.handling_fee = handling_fee_for(order)
            self.amount = order.total + self.handling_fee
        self.paid_at = payment.paid_at if payment else None
        self.reference = payment.provider_ref if payment else ''
        self.state = payment_state(
            amount=self.amount,
            is_paid=payment is not None and payment.status == Payment.Status.PAID,
            is_cash=order.payment_method == Order.PaymentMethod.COD,
            holds_money=payment is not None and _holds_money(payment),
            is_unpaid_online=order.payment_due_at is not None,
            may_be_paid=may_be_paid(order),
            is_cancelled=order.status == Order.Status.CANCELLED,
            is_delivered=order.status == Order.Status.DELIVERED,
        )


def _holds_money(payment: Payment) -> bool:
    """True while a bank or our account holds money for this payment that was not sent back."""
    for attempt in payment.attempts.all():
        if attempt.status == PaymentAttempt.Status.AUTHORIZED:
            return True
        refunded_paise = sum(
            refund.amount_paise for refund in attempt.refunds.all()
            if refund.status in REAL_REFUNDS
        )
        is_captured = attempt.status == PaymentAttempt.Status.CAPTURED
        if is_captured and attempt.amount_paise > refunded_paise:
            return True
    return False


class OrderHistoryProductSerializer(serializers.Serializer):
    """One product and pack size of a past order."""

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
            'id', 'code', 'created_at', 'status', 'status_display', 'payment_method', 'payment_due_at',
            'payment_state', 'payment_state_display', 'amount', 'products',
        ]
        read_only_fields = fields


class OrderHistoryPageSerializer(serializers.Serializer):
    """A page of past orders, and where the next one starts."""

    results = OrderHistoryRowSerializer(many=True)
    next_before = serializers.IntegerField(
        allow_null=True, help_text='Send it as `before` for the older orders; null on the last page.',
    )


def refund_state(refund: PaymentRefund) -> RefundState:
    is_back = refund.status == PaymentRefund.Status.PROCESSED
    return RefundState.SENT_BACK if is_back else RefundState.ON_ITS_WAY


class OrderRefundSerializer(serializers.Serializer):
    """Money going back to the customer. The staff's reason is not shown."""

    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    status = serializers.SerializerMethodField()
    status_display = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField()

    @extend_schema_field(serializers.ChoiceField(choices=RefundState.choices))
    def get_status(self, refund):
        return refund_state(refund).value

    def get_status_display(self, refund) -> str:
        return refund_state(refund).label


class OrderPaymentSerializer(serializers.Serializer):
    """How one order is paid. `amount` is the order total plus the handling fee."""

    payment_state = serializers.ChoiceField(source='state', choices=PaymentState.choices)
    payment_state_display = serializers.CharField(source='state.label')
    amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    handling_fee = serializers.DecimalField(max_digits=8, decimal_places=2)
    paid_at = serializers.DateTimeField(allow_null=True)
    reference = serializers.CharField(allow_blank=True)
    refunds = OrderRefundSerializer(many=True)
    cash_on_delivery_amount = serializers.DecimalField(
        max_digits=10, decimal_places=2, allow_null=True,
        help_text='What it costs in cash, the fee included; null unless you can switch to it.',
    )


def order_payment_answer(order: Order) -> Response:
    """How this order is paid, as the customer sees it."""
    cost = OrderCost(order)
    cost.refunds = PaymentRefund.objects.filter(
        attempt__payment__order=order, status__in=REAL_REFUNDS,
    ).order_by('created_at', 'id')
    can_switch = may_switch_to_cash(order)
    cost.cash_on_delivery_amount = order.total + COD_HANDLING_FEE if can_switch else None
    return Response(OrderPaymentSerializer(cost).data)


def own_order(request, order_id: int) -> Order | None:
    return (
        Order.objects.filter(id=order_id, customer=request.user).select_related('payment').first()
    )


def order_not_found() -> Response:
    return Response(
        PaymentErrorSerializer({'detail': 'Order not found.'}).data,
        status=status.HTTP_404_NOT_FOUND,
    )


def bought_products(order: Order) -> list[dict]:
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
    """The signed-in customer's past orders."""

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
            .select_related('payment').prefetch_related(
                Prefetch('items', OrderItem.objects.order_by('id')),
                'items__variant__product', 'payment__attempts__refunds',
            )
        )
        before = request.query_params.get('before', '')
        if before.isdecimal() and len(before) <= LONGEST_ID:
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
    """What one of the customer's own orders costs, and whether it is paid."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={
        200: OrderPaymentSerializer, 401: PaymentErrorSerializer, 404: PaymentErrorSerializer,
    })
    def get(self, request, order_id):
        """How one of your own orders is paid, with its fee and refunds."""
        order = own_order(request, order_id)
        return order_not_found() if order is None else order_payment_answer(order)
