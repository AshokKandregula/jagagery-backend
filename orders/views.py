"""Address book + checkout endpoints. All require a logged-in customer."""

from rest_framework import mixins, viewsets
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from accounts.authentication import CustomerTokenAuthentication

from .models import Address, Order, WholesaleQuote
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

    def create(self, request, *args, **kwargs):
        # Validate + build with the WRITE serializer, then respond with the READ shape.
        writer = self.get_serializer(data=request.data)
        writer.is_valid(raise_exception=True)
        order = writer.save()
        reader = OrderReadSerializer(order, context=self.get_serializer_context())
        return Response(reader.data, status=201)


class WholesaleQuoteViewSet(mixins.CreateModelMixin, viewsets.GenericViewSet):
    """Public enquiry endpoint; staff owns quote pricing and status changes."""

    permission_classes = [AllowAny]
    queryset = WholesaleQuote.objects.all()
    serializer_class = WholesaleQuoteSerializer
