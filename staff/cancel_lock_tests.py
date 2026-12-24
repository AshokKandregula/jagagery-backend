"""Two requests on one order at the same moment: run by tests/test_cancel_on_postgres.py only.

They need PostgreSQL row locks, so the file is not named tests_*.py: `manage.py test` runs
those on SQLite.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from orders.models import Order, OrderItem

from .tests import make_order


class MovesAtTheSameMomentTests(TransactionTestCase):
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
