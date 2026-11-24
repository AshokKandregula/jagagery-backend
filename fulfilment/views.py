"""Customer-facing order tracking (design 1d / 3h).

  GET /api/orders/<order_id>/tracking/   -> order status + parcel + journey timeline

Creating shipments and adding tracking stops is an OPS action done from the Django
admin (the mill console), not a customer endpoint — so it's intentionally not here.
"""

from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomerTokenAuthentication
from orders.models import Order
from orders.serializers import OrderItemReadSerializer

from .serializers import ShipmentSerializer


class OrderTrackingView(APIView):
    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, order_id):
        # 404 (not 403) if it isn't the caller's order — don't reveal it exists.
        try:
            order = Order.objects.get(id=order_id, customer=request.user)
        except Order.DoesNotExist:
            return Response({'detail': 'Order not found.'}, status=404)

        shipment = getattr(order, 'shipment', None)
        return Response({
            'order': order.code,
            'status': order.status,
            'status_display': order.get_status_display(),
            'placed_at': order.created_at,
            'items': OrderItemReadSerializer(order.items.all(), many=True).data,
            'shipment': ShipmentSerializer(shipment).data if shipment else None,
        })
