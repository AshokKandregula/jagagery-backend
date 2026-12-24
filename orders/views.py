"""Address book + checkout endpoints. All require a logged-in customer."""

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from accounts.authentication import CustomerTokenAuthentication

from .models import Address, Order, WholesaleQuote
from .request_key import OrderConflictSerializer, find_placed_order
from .serializers import (
    AddressSerializer,
    OrderCreateSerializer,
    OrderReadSerializer,
    WholesaleQuoteSerializer,
)


class AddressViewSet(viewsets.ModelViewSet):
    """CRUD for the current customer's saved addresses."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]
    serializer_class = AddressSerializer

    def get_queryset(self):
        # A customer can only ever see/touch their OWN addresses.
        return Address.objects.filter(customer=self.request.user)

    def perform_create(self, serializer):
        serializer.save(customer=self.request.user)


class OrderViewSet(mixins.CreateModelMixin,
                   mixins.ListModelMixin,
                   mixins.RetrieveModelMixin,
                   viewsets.GenericViewSet):
    """Place an order (create), then list/retrieve your own orders."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return (
            Order.objects
            .filter(customer=self.request.user)
            .prefetch_related('items__variant__product')
        )

    def get_serializer_class(self):
        # Different shape for writing (checkout) vs reading (order summary).
        if self.action == 'create':
            return OrderCreateSerializer
        return OrderReadSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['customer'] = self.request.user   # the checkout serializer needs this
        return context

    @extend_schema(
        request=OrderCreateSerializer,
        responses={
            200: OrderReadSerializer, 201: OrderReadSerializer, 409: OrderConflictSerializer,
        },
    )
    @transaction.atomic
    def create(self, request, *args, **kwargs):
        """Place an order. 200 is the order this `request_key` already placed; 409 means the
        key was used with other details and nothing was placed."""
        # Before any other check: stock or a coupon may have run out since the first try.
        order = find_placed_order(request.user, request.data)
        is_new = order is None
        if is_new:
            writer = self.get_serializer(data=request.data)
            writer.is_valid(raise_exception=True)
            order = writer.save()
        # Validate + build with the WRITE serializer, then respond with the READ shape.
        reader = OrderReadSerializer(order, context=self.get_serializer_context())
        return Response(reader.data, status=201 if is_new else 200)


class WholesaleQuoteViewSet(mixins.CreateModelMixin, viewsets.GenericViewSet):
    """Public enquiry endpoint; staff owns quote pricing and status changes."""

    permission_classes = [AllowAny]
    queryset = WholesaleQuote.objects.all()
    serializer_class = WholesaleQuoteSerializer
