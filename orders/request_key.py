"""One key, one order: a checkout request sent again gets the order it already made.

Call `find_placed_order` inside the transaction that places the order. It locks the
customer first, so of two equal requests at the same moment the second one waits here,
before any stock is taken, and then finds the first one's order.
"""

from collections import Counter

from rest_framework import serializers, status
from rest_framework.exceptions import APIException

from accounts.models import Customer

from .models import Order
from .serializers import OrderCreateSerializer, RequestKeySerializer

ORDER_CANCELLED = (
    'Your earlier order from this bag was cancelled. '
    'Look at your orders before you order again.'
)


class RequestKeyUsed(APIException):
    """The key belongs to an order that cannot be given back, so nothing is placed."""

    status_code = status.HTTP_409_CONFLICT
    default_code = 'request_key_used'
    default_detail = (
        'An order with other details was already placed from this bag. '
        'Look at your orders before you order again.'
    )


class OrderConflictSerializer(serializers.Serializer):
    """Why the order was not placed, fit to show to the customer."""

    detail = serializers.CharField()


class RepeatedOrderSerializer(OrderCreateSerializer):
    """Reads a request that already made its order. The coupon may have ended since."""

    def validate_coupon(self, code):
        return code.upper()


def find_placed_order(customer: Customer, data) -> Order | None:
    """The order this request already made, or None if it is new."""
    asked = RequestKeySerializer(data=data)
    asked.is_valid(raise_exception=True)
    key = asked.validated_data.get('request_key')
    if not key:
        return None
    # no_key: an order saved without a key checks this row too, while it holds the stock
    # we wait for next. The full lock would block it, and both would wait for ever.
    Customer.objects.select_for_update(no_key=True).get(pk=customer.pk)
    order = Order.objects.filter(customer=customer, request_key=key).first()
    if order is None:
        return None
    repeated = RepeatedOrderSerializer(data=data)
    repeated.is_valid(raise_exception=True)
    if not _is_made_from(order, repeated.validated_data):
        raise RequestKeyUsed
    if order.status == Order.Status.CANCELLED:
        raise RequestKeyUsed(ORDER_CANCELLED)
    return order


def _is_made_from(order: Order, asked: dict) -> bool:
    packs_asked, packs_ordered = Counter(), Counter()
    for line in asked['items']:
        packs_asked[line['variant'].pk] += line['quantity']
    # One line of the bag can be several lines of the order, one for each lot.
    for item in order.items.all():
        packs_ordered[item.variant_id] += item.quantity
    return (
        packs_asked == packs_ordered
        and all(getattr(order, f'ship_{part}') == text for part, text in asked['address'].items())
        and order.payment_method == asked['payment_method']
        and order.coupon_code == asked.get('coupon', '')
    )
