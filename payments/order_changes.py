"""What a customer can change on an order they placed.

  GET/POST /api/orders/{order_id}/cancellation/     -> may it be cancelled; cancel it
  POST     /api/orders/{order_id}/cash-on-delivery/ -> pay an unpaid online order in cash
"""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomerTokenAuthentication
from orders.cancellation import CUSTOMER_REASONS, cancelled_text, may_cancel
from orders.models import Cancellation, Order

from .cancel import OrderMoney, cancel_order, switch_to_cash
from .ledger import PaymentRefused
from .order_history import (
    OrderPaymentSerializer,
    order_not_found,
    order_payment_answer,
    own_order,
)
from .paise import from_paise
from .payment_state import CancelRefundState
from .serializers import PaymentErrorSerializer

_REASON_CHOICES = [(reason.value, reason.label) for reason in CUSTOMER_REASONS]


class CancelReasonSerializer(serializers.Serializer):
    """A reason to choose from."""

    code = serializers.ChoiceField(choices=_REASON_CHOICES)
    label = serializers.CharField()


class OrderCancelSerializer(serializers.Serializer):
    """Body to cancel an order."""

    reason = serializers.ChoiceField(choices=_REASON_CHOICES)


class OrderCancellationSerializer(serializers.Serializer):
    """Whether an order can be cancelled, and what happened if it was."""

    can_cancel = serializers.BooleanField()
    reasons = CancelReasonSerializer(many=True, help_text='Empty when it cannot be cancelled.')
    refund_amount = serializers.DecimalField(
        max_digits=10, decimal_places=2,
        help_text='Before: what a cancel would send back now. After: all that goes back.',
    )
    refund_state = serializers.ChoiceField(
        choices=CancelRefundState.choices, allow_null=True, help_text='Null until cancelled.',
    )
    refund_state_display = serializers.CharField(allow_blank=True)
    cancelled_at = serializers.DateTimeField(
        allow_null=True, help_text='Also null for an order cancelled before this was recorded.',
    )
    cancelled_text = serializers.CharField(
        allow_blank=True, help_text='Who cancelled it, in words; empty until cancelled.',
    )


def _cancellation_answer(order: Order) -> Response:
    money = OrderMoney.of(order)
    record = Cancellation.objects.filter(order=order).first()
    is_cancelled = order.status == Order.Status.CANCELLED
    can_cancel = may_cancel(order.status, Cancellation.By.CUSTOMER)
    reasons = CUSTOMER_REASONS if can_cancel else []
    return Response(OrderCancellationSerializer({
        'can_cancel': can_cancel,
        'reasons': [{'code': reason, 'label': reason.label} for reason in reasons],
        'refund_amount': from_paise(money.received) if is_cancelled else money.still_to_refund,
        'refund_state': money.refund_state if is_cancelled else None,
        'refund_state_display': money.refund_state.label if is_cancelled else '',
        'cancelled_at': record.created_at if record else None,
        'cancelled_text': cancelled_text(record) if is_cancelled else '',
    }).data)


class OrderCancellationView(APIView):
    """Cancel one of your own orders."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={
        200: OrderCancellationSerializer, 401: PaymentErrorSerializer, 404: PaymentErrorSerializer,
    })
    def get(self, request, order_id):
        """Whether your order can be cancelled and what goes back; or how its cancel went."""
        order = own_order(request, order_id)
        return order_not_found() if order is None else _cancellation_answer(order)

    @extend_schema(
        request=OrderCancelSerializer,
        responses={
            200: OrderCancellationSerializer, 400: PaymentErrorSerializer,
            401: PaymentErrorSerializer, 404: PaymentErrorSerializer,
        },
    )
    def post(self, request, order_id):
        """Cancel the whole order until the mill packs it. A repeat changes nothing."""
        order = own_order(request, order_id)
        if order is None:
            return order_not_found()
        body = OrderCancelSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        try:
            cancel_order(
                order.pk, by=Cancellation.By.CUSTOMER, reason=body.validated_data['reason'],
            )
        except PaymentRefused as exc:
            return _refused(exc)
        return _cancellation_answer(own_order(request, order_id))


class SwitchToCashView(APIView):
    """Pay an unpaid online order in cash instead."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=None,
        responses={
            200: OrderPaymentSerializer, 400: PaymentErrorSerializer,
            401: PaymentErrorSerializer, 404: PaymentErrorSerializer,
        },
    )
    def post(self, request, order_id):
        """Switch to cash on delivery, with its fee. A repeat changes nothing."""
        order = own_order(request, order_id)
        if order is None:
            return order_not_found()
        try:
            switch_to_cash(order)
        except PaymentRefused as exc:
            return _refused(exc)
        return order_payment_answer(own_order(request, order_id))


def _refused(exc):
    return Response(
        PaymentErrorSerializer({'detail': str(exc)}).data, status=status.HTTP_400_BAD_REQUEST,
    )
