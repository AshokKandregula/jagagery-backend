"""Two requests on one stock row. SQLite has no row locks, so test_stock_on_postgres.py runs this in CI."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from catalog.models import Batch, InventoryItem, Product, ProductVariant
from orders.stock import lock_stock


class StockLockOrderTests(TransactionTestCase):
    client_class = APIClient

    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        login = self.client.post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {login.data["token"]}')
        today = timezone.localdate()
        variant = ProductVariant.objects.create(
            product=Product.objects.create(name='Bellam'), pack_size_grams=500,
            price=Decimal('180.00'), mrp=Decimal('210.00'),
        )
        batch = Batch.objects.create(
            batch_code='LOT-1', manufactured_on=today, expires_on=today + timedelta(days=30),
            pressed_kg=Decimal('10.00'), remaining_kg=Decimal('10.00'),
        )
        self.item = InventoryItem.objects.create(variant=variant, batch=batch, quantity=10)

    def test_edit_waiting_for_a_checkout_does_not_hold_the_lot_it_needs(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                lock_stock({self.item.variant_id})
                edit = pool.submit(self._set_quantity, 7)
                self._wait_until_blocked_by_us(edit)
                Batch.objects.select_for_update(nowait=True).get(pk=self.item.batch_id)
            response = edit.result()

        self.assertEqual(response.status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, 7)

    def _set_quantity(self, quantity):
        try:
            return self.client.patch(
                f'/api/staff/inventory/{self.item.pk}/', {'quantity': quantity}, format='json',
            )
        finally:
            connection.close()

    def _wait_until_blocked_by_us(self, edit):
        deadline = time.monotonic() + 20
        while not edit.done() and time.monotonic() < deadline:
            with connection.cursor() as cursor:
                cursor.execute(
                    'SELECT EXISTS (SELECT 1 FROM pg_locks'
                    ' WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))'
                )
                if cursor.fetchone()[0]:
                    return
            time.sleep(0.05)
        self.fail('The stock edit did not wait for the stock row.')
