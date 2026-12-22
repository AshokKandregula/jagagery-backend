"""An online order nobody has paid is not offered to the mill."""

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from orders.models import Order
from payments.testing import RazorpayTestCase


class UnpaidOrdersAtTheMillTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        get_user_model().objects.create_user(username='mill', password='pw', is_staff=True)

    def as_staff(self):
        self.client.credentials()
        response = self.client.post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.sign_in(response.data['token'])

    def queue(self):
        return [row['code'] for row in self.client.get('/api/staff/orders/').data]

    def test_an_unpaid_order_is_in_neither_queue(self):
        unpaid = self.place_order()
        cod = self.place_order(method='COD')
        self.as_staff()
        self.assertEqual(self.queue(), [cod.code])
        dashboard = self.client.get('/api/staff/dashboard/').data
        self.assertEqual([row['code'] for row in dashboard['queue']], [cod.code])
        self.assertEqual(dashboard['orders_today']['total'], 1)
        detail = self.client.get(f'/api/staff/orders/{unpaid.id}/').data
        self.assertEqual(detail['status_display'], 'Awaiting payment')

    def test_an_unpaid_order_cannot_be_moved(self):
        order = self.place_order()
        self.as_staff()
        for status in ('PACKED', 'CANCELLED'):
            response = self.client.patch(
                f'/api/staff/orders/{order.id}/', {'status': status}, format='json',
            )
            self.assertEqual(response.status_code, 400)
            self.assertIn('not paid', response.data['detail'])
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING')

    def test_a_paid_order_joins_the_queue_and_can_be_packed(self):
        order = self.place_paid_order()
        self.as_staff()
        self.assertEqual(self.queue(), [order.code])
        response = self.client.patch(
            f'/api/staff/orders/{order.id}/', {'status': 'PACKED'}, format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status_display'], 'Packed')

    def test_the_database_itself_refuses_to_pack_an_unpaid_order(self):
        order = self.place_order()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.filter(pk=order.pk).update(status=Order.Status.PACKED)

    def test_customers_see_that_the_order_waits_for_payment(self):
        order = self.place_order()
        read = self.client.get(f'/api/orders/{order.id}/').data
        self.assertEqual(read['status_display'], 'Awaiting payment')
        self.assertIsNotNone(read['payment_due_at'])
        tracking = self.client.get(f'/api/orders/{order.id}/tracking/').data
        self.assertEqual(tracking['status_display'], 'Awaiting payment')
