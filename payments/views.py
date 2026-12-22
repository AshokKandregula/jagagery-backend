"""Payment endpoints.

  GET  /api/payments/options/            -> is online payment available?
  POST /api/payments/            {order} -> start paying, or pay again after a failure
  POST /api/payments/{id}/confirm/       -> hand in the proof from Razorpay's window
  POST /api/payments/webhooks/razorpay/  -> Razorpay tells us what happened (signed)
"""

import json
import logging

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomerTokenAuthentication
from orders.models import Order

from . import gateway
from .ledger import PaymentRefused, confirm_payment, start_online_payment
from .models import COD_HANDLING_FEE, Payment
from .serializers import (
    PaymentConfirmSerializer,
    PaymentCreateSerializer,
    PaymentErrorSerializer,
    PaymentOptionsSerializer,
    PaymentSerializer,
    RazorpayEventOutcomeSerializer,
)
from .signatures import webhook_signature_ok
from .webhooks import handle_event

logger = logging.getLogger(__name__)

NOT_AVAILABLE = (
    'Online payment is not available right now. You can order with cash on delivery.'
)
NO_ANSWER = 'The payment service did not answer. Your order is safe; try again in a minute.'

NOT_ACCEPTED = (
    'Online payment did not work for this order. You can place it again with cash on delivery.'
)


def _detail(message, code):
    return Response(PaymentErrorSerializer({'detail': message}).data, status=code)


class PaymentViewSet(viewsets.GenericViewSet):
    """Pay for your own orders."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = PaymentSerializer

    def get_queryset(self):
        # Only payments on the current customer's orders.
        return Payment.objects.filter(order__customer=self.request.user).select_related('order')

    @extend_schema(responses={200: PaymentOptionsSerializer}, auth=[])
    @action(
        detail=False, methods=['get'], url_path='options',
        authentication_classes=[], permission_classes=[AllowAny], pagination_class=None,
    )
    def payment_options(self, request):
        """Say whether online payment works, before an order is placed."""
        return Response(PaymentOptionsSerializer({
            'is_online_available': gateway.is_configured(),
        }).data)

    @extend_schema(
        request=PaymentCreateSerializer,
        responses={
            200: PaymentSerializer, 201: PaymentSerializer,
            400: PaymentErrorSerializer, 404: PaymentErrorSerializer,
            503: PaymentErrorSerializer,
        },
    )
    def create(self, request):
        """Start paying for an order. Call it again to retry: 200 with the same payment."""
        serializer = PaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # The order must exist AND belong to the caller.
        try:
            order = Order.objects.get(
                id=serializer.validated_data['order'], customer=request.user,
            )
        except Order.DoesNotExist:
            return _detail('Order not found.', status.HTTP_404_NOT_FOUND)

        is_new = not Payment.objects.filter(order=order).exists()
        if order.payment_method == Order.PaymentMethod.COD:
            if not is_new:
                return _detail(
                    'This order already has a payment.', status.HTTP_400_BAD_REQUEST,
                )
            payment = Payment.objects.create(
                order=order, provider=Payment.Provider.COD,
                handling_fee=COD_HANDLING_FEE, amount=order.total + COD_HANDLING_FEE,
            )
        else:
            if not gateway.is_configured():
                return _detail(NOT_AVAILABLE, status.HTTP_503_SERVICE_UNAVAILABLE)
            try:
                payment = start_online_payment(order)
            except PaymentRefused as exc:
                return _detail(str(exc), status.HTTP_400_BAD_REQUEST)
            except gateway.GatewayRejected as exc:
                logger.error('Order %s: online payment did not start. %s', order.code, exc)
                return _detail(NOT_ACCEPTED, status.HTTP_503_SERVICE_UNAVAILABLE)
            except gateway.GatewayError as exc:
                logger.error('Order %s: online payment did not start. %s', order.code, exc)
                return _detail(NO_ANSWER, status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(
            PaymentSerializer(payment).data,
            status=status.HTTP_201_CREATED if is_new else status.HTTP_200_OK,
        )

    @extend_schema(
        request=PaymentConfirmSerializer,
        responses={
            200: PaymentSerializer, 400: PaymentErrorSerializer,
            404: PaymentErrorSerializer, 503: PaymentErrorSerializer,
        },
    )
    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        """Hand in the proof of an online payment. PENDING means the bank is not done yet."""
        try:
            payment = self.get_queryset().get(pk=pk)
        except Payment.DoesNotExist:
            return _detail('Payment not found.', status.HTTP_404_NOT_FOUND)
        serializer = PaymentConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            payment = confirm_payment(
                payment,
                razorpay_payment_id=serializer.validated_data['razorpay_payment_id'],
                signature=serializer.validated_data['razorpay_signature'],
            )
        except PaymentRefused as exc:
            return _detail(str(exc), status.HTTP_400_BAD_REQUEST)
        except gateway.GatewayError as exc:
            logger.error('Order %s: payment could not be checked. %s', payment.order.code, exc)
            return _detail(NO_ANSWER, status.HTTP_503_SERVICE_UNAVAILABLE)
        return Response(PaymentSerializer(payment).data)


class RazorpayWebhookView(APIView):
    """Razorpay's own calls. Public, because the signature is the sign-in."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request={'application/json': {'type': 'object'}},
        responses={200: RazorpayEventOutcomeSerializer, 400: PaymentErrorSerializer},
        auth=[],
    )
    def post(self, request):
        """Handle one signed event. Any other answer than 200 makes Razorpay send it again."""
        # The signature covers the exact bytes, so they are checked before any parsing.
        is_signed = webhook_signature_ok(
            request.body, request.headers.get('X-Razorpay-Signature', ''),
            [settings.RAZORPAY_WEBHOOK_SECRET, settings.RAZORPAY_WEBHOOK_SECRET_PREVIOUS],
        )
        if not is_signed:
            logger.warning(
                'Refused a Razorpay event: %s',
                'wrong signature' if settings.RAZORPAY_WEBHOOK_SECRET
                else 'RAZORPAY_WEBHOOK_SECRET is not set',
            )
            return _detail('Invalid signature.', status.HTTP_400_BAD_REQUEST)
        event_id = request.headers.get('X-Razorpay-Event-Id', '')
        if not event_id:
            return _detail('Missing event id.', status.HTTP_400_BAD_REQUEST)
        try:
            outcome = handle_event(event_id, json.loads(request.body))
        except (json.JSONDecodeError, gateway.MalformedEntity):
            logger.exception('A signed Razorpay event could not be read')
            return _detail('Unreadable event.', status.HTTP_400_BAD_REQUEST)
        return Response(RazorpayEventOutcomeSerializer({'outcome': outcome}).data)
