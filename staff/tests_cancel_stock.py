"""An order cancelled at the mill gives its packs back to the lots they came from, once."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from orders.models import Order, OrderItem
from payments.models import PaymentAttempt
from payments.testing import RazorpayTestCase

from .tests import make_order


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

    def test_money_that_arrives_after_the_cancel_is_owed_back_and_moves_no_packs(self):
        order = self.place_paid_order()
        self.move(order, 'CANCELLED')
        self.deliver('order.paid', {'payment': self.razorpay.pay('order_1', 'pay_2')})
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(self.packs(), [10, 1])
        owed = PaymentAttempt.objects.to_give_back().values_list('owed_paise', flat=True)
        self.assertEqual(list(owed), [42700, 42700])


@skipUnlessDBFeature('has_select_for_update')
class MovesAtTheSameMomentTests(TransactionTestCase):
    """Needs real row locks: tests/test_cancel_on_postgres.py runs it in CI."""

    def setUp(self):
        get_user_model().objects.create_user(username='mill', password='pw', is_staff=True)
        login = APIClient().post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.staff_token = login.data['token']
        today = timezone.localdate()
        variant = ProductVariant.objects.create(
            product=Product.objects.create(name='Jaggery Block'), pack_size_grams=500,
            price=Decimal('180.00'), mrp=Decimal('220.00'),
        )
        lot = Batch.objects.create(
            batch_code='AJ-1', manufactured_on=today, expires_on=today + timedelta(days=90),
        )
        self.stock = InventoryItem.objects.create(variant=variant, batch=lot, quantity=8)
        self.order = make_order(Customer.objects.create(phone='+919000000001'))
        OrderItem.objects.create(
            order=self.order, variant=variant, batch=lot, quantity=2,
            unit_price=Decimal('180.00'), line_total=Decimal('360.00'),
        )

    def move(self, status):
        """One request from the mill, on a database connection of its own."""
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {self.staff_token}')
        try:
            return client.patch(
                f'/api/staff/orders/{self.order.pk}/', {'status': status}, format='json',
            ).status_code
        finally:
            connection.close()

    def wait_until_blocked(self, requests):
        """Return once this many requests wait for a lock, so that they really overlap."""
        give_up_at = time.monotonic() + 30
        blocked = 0
        while blocked != requests:
            self.assertLess(time.monotonic(), give_up_at, f'{blocked} of {requests} are waiting')
            time.sleep(0.02)
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted')
                blocked = cursor.fetchone()[0]

    def test_two_cancels_at_the_same_moment_give_the_packs_back_once(self):
        with ThreadPoolExecutor() as pool, transaction.atomic():
            Order.objects.select_for_update().get(pk=self.order.pk)
            cancels = [pool.submit(self.move, 'CANCELLED') for _ in range(2)]
            self.wait_until_blocked(2)
        self.assertEqual([cancel.result() for cancel in cancels], [200, 200])
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 10)

    def test_an_order_cancelled_a_moment_ago_cannot_be_packed(self):
        with ThreadPoolExecutor() as pool, transaction.atomic():
            Order.objects.select_for_update().get(pk=self.order.pk)
            packing = pool.submit(self.move, 'PACKED')
            self.wait_until_blocked(1)
            Order.objects.filter(pk=self.order.pk).update(status=Order.Status.CANCELLED)
        self.assertEqual(packing.result(), 400)
        self.order.refresh_from_db()
        self.stock.refresh_from_db()
        self.assertEqual((self.order.status, self.stock.quantity), (Order.Status.CANCELLED, 8))
