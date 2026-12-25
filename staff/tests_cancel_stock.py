"""An order cancelled at the mill gives its packs back to the lots they came from, once."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import DatabaseError
from django.utils import timezone

from catalog.models import Batch, InventoryItem
from orders.models import Order
from payments.models import PaymentAttempt
from payments.testing import RazorpayTestCase


class CancelReturnsStockTests(RazorpayTestCase):
    """Two lots: 10 packs in the older one, 1 in the newer one, which checkout empties first."""

    def setUp(self):
        super().setUp()
        today = timezone.localdate()
        newer = Batch.objects.create(
            batch_code='AJ-NEW', manufactured_on=today, expires_on=today + timedelta(days=90),
        )
        InventoryItem.objects.create(variant=self.variant, batch=newer, quantity=1)
        get_user_model().objects.create_user(username='mill', password='pw', is_staff=True)
        self.client.credentials()
        login = self.client.post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.staff_token = login.data['token']
        self.sign_in()

    def move(self, order, status):
        self.sign_in(self.staff_token)
        response = self.client.patch(
            f'/api/staff/orders/{order.id}/', {'status': status}, format='json',
        )
        self.sign_in()
        return response

    def packs(self):
        """What is left in the older lot and in the newer one."""
        return list(InventoryItem.objects.order_by('batch_id').values_list('quantity', flat=True))

    def test_a_cancelled_order_to_pack_gives_each_lot_its_own_packs_back(self):
        order = self.place_order(method='COD', quantity=3)
        self.assertEqual(self.packs(), [8, 0])
        self.assertEqual(self.move(order, 'CANCELLED').data['status'], 'CANCELLED')
        self.assertEqual(self.packs(), [10, 1])

    def test_a_cancelled_packed_order_gives_its_packs_back(self):
        order = self.place_order(method='COD', quantity=3)
        self.move(order, 'PACKED')
        self.assertEqual(self.packs(), [8, 0])
        self.assertEqual(self.move(order, 'CANCELLED').status_code, 200)
        self.assertEqual(self.packs(), [10, 1])

    def test_a_second_cancel_gives_nothing_more_back(self):
        order = self.place_order(method='COD', quantity=3)
        self.move(order, 'CANCELLED')
        self.assertEqual(self.move(order, 'CANCELLED').status_code, 200)
        self.assertEqual(self.packs(), [10, 1])

    def test_only_the_order_that_is_cancelled_gives_packs_back(self):
        sold = self.place_order(method='COD', quantity=2)
        cancelled = self.place_order(method='COD', quantity=3)
        for status, code in [
            ('PACKED', 200), ('PACKED', 200), ('SHIPPED', 200), ('CANCELLED', 400),
            ('DELIVERED', 200), ('CANCELLED', 400),
        ]:
            self.assertEqual(self.move(sold, status).status_code, code)
            self.assertEqual(self.packs(), [6, 0])
        self.move(cancelled, 'CANCELLED')
        self.assertEqual(self.packs(), [9, 0])

    def test_a_cancel_that_fails_halfway_changes_nothing(self):
        order = self.place_order(method='COD', quantity=3)
        save = InventoryItem.save
        saved = []

        def fail_on_the_second_lot(item, **kwargs):
            if saved:
                raise DatabaseError
            saved.append(item)
            save(item, **kwargs)

        with patch.object(InventoryItem, 'save', fail_on_the_second_lot):
            with self.assertRaises(DatabaseError):
                self.move(order, 'CANCELLED')
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertEqual(self.packs(), [8, 0])

    def test_money_that_arrives_after_the_cancel_goes_back_and_moves_no_packs(self):
        order = self.place_paid_order()
        self.move(order, 'CANCELLED')
        self.deliver('order.paid', {'payment': self.razorpay.pay('order_1', 'pay_2')})
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(self.packs(), [10, 1])
        self.assertEqual(
            [(refund['payment_id'], refund['amount']) for refund in self.razorpay.refunds.values()],
            [('pay_1', 42700), ('pay_2', 42700)],
        )
        self.assertFalse(PaymentAttempt.objects.to_give_back().exists())
