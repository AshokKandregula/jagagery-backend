"""Two requests on one stock row. test_stock_on_postgres.py runs this: SQLite has no row locks."""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection, transaction
from django.utils import timezone
from rest_framework.test import APITransactionTestCase

from catalog.models import Batch, InventoryItem, Product, ProductVariant
from orders.stock import lock_stock


class StockLockOrderTests(APITransactionTestCase):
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

        self._assert_saved(edit, 7)

    def test_edit_waits_for_another_change_to_its_lot(self):
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                Batch.objects.select_for_update().get(pk=self.item.batch_id)
                edit = pool.submit(self._set_quantity, 7)
                self._wait_until_blocked_by_us(edit)

        self._assert_saved(edit, 7)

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
        outcome = edit.result().status_code if edit.done() else 'still running'
        self.fail(f'The stock edit did not wait for our lock: {outcome}.')

    def _assert_saved(self, edit, quantity):
        self.assertEqual(edit.result().status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.quantity, quantity)
