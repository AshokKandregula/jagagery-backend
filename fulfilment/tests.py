"""Tests for customer order tracking."""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from orders.models import Order

from .models import Shipment, TrackingEvent


class OrderTrackingTests(APITestCase):
    def setUp(self):
        self.customer = Customer.objects.create(phone='+919845022319')
        self.token = AuthToken.objects.create(key='f' * 40, customer=self.customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')
        self.order = Order.objects.create(
            customer=self.customer, ship_name='A', ship_phone='0', ship_line='l',
            ship_city='c', ship_pincode='560062', ship_state='KA',
            total=Decimal('697.00'),
        )

    def _url(self, order_id=None):
        return f'/api/orders/{order_id or self.order.id}/tracking/'

    def test_tracking_without_shipment(self):
        """Before dispatch there's no parcel yet, but status is still returned."""
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['order'], self.order.code)
        self.assertIsNone(response.data['shipment'])

    def test_tracking_with_shipment_and_journey(self):
        shipment = Shipment.objects.create(
            order=self.order, courier='Delhivery', awb='8829110234',
            status=Shipment.Status.OUT_FOR_DELIVERY,
            expected_delivery=timezone.localdate(),
        )
        now = timezone.now()
        TrackingEvent.objects.create(
            shipment=shipment, label='Packed at the mill',
            detail='Lot AJ-114 pulled from the cool room', happened_at=now - timedelta(days=1),
        )
        TrackingEvent.objects.create(
            shipment=shipment, label='Out for delivery',
            detail='Kanakapura Road hub · Ramesh K.', happened_at=now,
        )

        response = self.client.get(self._url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['shipment']['courier'], 'Delhivery')
        self.assertEqual(response.data['shipment']['awb'], '8829110234')
        # Journey is oldest-first (Model Meta ordering).
        events = response.data['shipment']['events']
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]['label'], 'Packed at the mill')
        self.assertEqual(events[1]['label'], 'Out for delivery')

    def test_cannot_track_someone_elses_order(self):
        other = Customer.objects.create(phone='+910000000000')
        other_order = Order.objects.create(
            customer=other, ship_name='X', ship_phone='0', ship_line='l',
            ship_city='c', ship_pincode='000000', ship_state='NA', total=Decimal('1'),
        )
        response = self.client.get(self._url(other_order.id))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_requires_authentication(self):
        self.client.credentials()
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
