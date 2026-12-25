"""The same order sent twice at the same moment: run by tests/test_request_key_on_postgres.py only.

They need PostgreSQL row locks, so the file is not named tests_*.py: `manage.py test` runs
those on SQLite.
"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

from django.db import connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant

from .models import Order
from .stock import lock_stock


class SameOrderAtTheSameMomentTests(TransactionTestCase):
    def setUp(self):
        self.customer = Customer.objects.create(phone='+919000000001')
        AuthToken.objects.create(key='c' * 40, customer=self.customer)
        today = timezone.localdate()
        self.variant = ProductVariant.objects.create(
            product=Product.objects.create(name='Jaggery Block', is_published=True),
            pack_size_grams=500, price=Decimal('180.00'), mrp=Decimal('220.00'),
        )
        lot = Batch.objects.create(
            batch_code='AJ-1', manufactured_on=today, expires_on=today + timedelta(days=90),
        )
        # Just enough for one order: the second must not be told that it is sold out.
        self.stock = InventoryItem.objects.create(variant=self.variant, batch=lot, quantity=2)

    def place(self):
        """One request from a phone, on a database connection of its own."""
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {"c" * 40}')
        try:
            response = client.post('/api/orders/', {
                'items': [{'variant': self.variant.id, 'quantity': 2}],
                'address': {
                    'name': 'Test Customer', 'phone': '+919000000001', 'line': '1 Test Street',
                    'city': 'Anakapalli', 'pincode': '531001', 'state': 'Andhra Pradesh',
                },
                'payment_method': 'COD', 'request_key': 'web-0123456789abcdef',
            }, format='json')
            return response.status_code, response.data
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

    def test_two_equal_requests_at_once_are_one_order(self):
        with ThreadPoolExecutor() as pool, transaction.atomic():
            Customer.objects.select_for_update().get(pk=self.customer.pk)
            requests = [pool.submit(self.place) for _ in range(2)]
            self.wait_until_blocked(2)
        answers = [request.result() for request in requests]
        self.assertEqual(sorted(code for code, _ in answers), [200, 201], answers)
        self.assertEqual(answers[0][1]['id'], answers[1][1]['id'])
        self.assertEqual(Order.objects.count(), 1)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 0)

    def test_an_order_without_a_key_at_the_same_moment_does_not_deadlock(self):
        with ThreadPoolExecutor() as pool:
            with transaction.atomic():
                # An older app's checkout: it holds the stock, then saves its order.
                lock_stock({self.variant.pk})
                with_key = pool.submit(self.place)
                self.wait_until_blocked(1)
                Order.objects.create(customer=self.customer)
            self.assertEqual(with_key.result()[0], 201)
        self.assertEqual(Order.objects.count(), 2)
