"""Payment endpoints (mock gateway).

  POST /api/payments/            {order}   -> create a payment intent for your order
  POST /api/payments/{id}/confirm/         -> simulate the gateway confirming success
"""

import secrets

from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.authentication import CustomerTokenAuthentication
from orders.models import Order

from .models import COD_HANDLING_FEE, Payment
from .serializers import PaymentCreateSerializer, PaymentSerializer


class PaymentViewSet(viewsets.GenericViewSet):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = PaymentSerializer

    def get_queryset(self):
        # Only payments on the current customer's orders.
        return Payment.objects.filter(order__customer=self.request.user)

    def create(self, request):
        serializer = PaymentCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # The order must exist AND belong to the caller.
        try:
            order = Order.objects.get(
                id=serializer.validated_data['order'], customer=request.user,
            )
        except Order.DoesNotExist:
            return Response({'detail': 'Order not found.'},
                            status=status.HTTP_404_NOT_FOUND)

        if hasattr(order, 'payment'):
            return Response({'detail': 'This order already has a payment.'},
                            status=status.HTTP_400_BAD_REQUEST)

        # COD adds a handling fee; card/UPI/netbanking go through (mock) Razorpay.
        if order.payment_method == Order.PaymentMethod.COD:
            provider = Payment.Provider.COD
            handling_fee = COD_HANDLING_FEE
        else:
            provider = Payment.Provider.RAZORPAY
            handling_fee = 0

        payment = Payment.objects.create(
            order=order,
            provider=provider,
            handling_fee=handling_fee,
            amount=order.total + handling_fee,
            # A real Razorpay call would return an order id here; we mock one.
            provider_ref=f'mock_{secrets.token_hex(8)}',
        )
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def confirm(self, request, pk=None):
        """Simulate the gateway telling us the payment succeeded."""
        try:
            payment = self.get_queryset().get(pk=pk)
        except Payment.DoesNotExist:
            return Response({'detail': 'Payment not found.'},
                            status=status.HTTP_404_NOT_FOUND)

        payment.status = Payment.Status.PAID
        payment.paid_at = timezone.now()
        payment.save(update_fields=['status', 'paid_at'])
        return Response(PaymentSerializer(payment).data, status=status.HTTP_200_OK)
