"""Requests on one order at the same moment: run by tests/test_cancel_on_postgres.py only.

They need PostgreSQL row locks, so the file is not named tests_*.py: `manage.py test` runs
those on SQLite. Each request has a database connection of its own.
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from orders.models import Cancellation, Order
from staff.models import StaffToken

from .models import PaymentRefund
from .testing import KEY_SECRET, WEBHOOK_SECRET, sign, use_fake_razorpay

CUSTOMER, STAFF = 'c' * 40, 's' * 40


class CancelAtTheSameMomentTests(TransactionTestCase):
    def setUp(self):
        self.razorpay = use_fake_razorpay(self)
        AuthToken.objects.create(
            key=CUSTOMER, customer=Customer.objects.create(phone='+919000000001'),
        )
        mill = get_user_model().objects.create_user(username='mill', password='pw', is_staff=True)
        StaffToken.objects.create(key=STAFF, user=mill)
        today = timezone.localdate()
        self.variant = ProductVariant.objects.create(
            product=Product.objects.create(name='Jaggery Block', is_published=True),
            pack_size_grams=500, price=Decimal('180.00'), mrp=Decimal('220.00'),
        )
        lot = Batch.objects.create(
            batch_code='AJ-1', manufactured_on=today, expires_on=today + timedelta(days=90),
        )
        self.stock = InventoryItem.objects.create(variant=self.variant, batch=lot, quantity=10)
        self.order = self.place_order()

    def send(self, token, method, path, body=None):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        return getattr(client, method)(path, body, format='json')

    def place_order(self):
        """An online order of 427.00 whose payment was started."""
        placed = self.send(CUSTOMER, 'post', '/api/orders/', {
            'items': [{'variant': self.variant.id, 'quantity': 2}],
            'address': {
                'name': 'Test Customer', 'phone': '+919000000001', 'line': '1 Test Street',
                'city': 'Anakapalli', 'pincode': '531001', 'state': 'Andhra Pradesh',
            },
            'payment_method': 'UPI',
        })
        self.payment = self.send(CUSTOMER, 'post', '/api/payments/', {'order': placed.data['id']}).data
        return Order.objects.get(pk=placed.data['id'])

    def pay(self):
        self.razorpay.pay('order_1')
        paid = self.send(CUSTOMER, 'post', f'/api/payments/{self.payment["id"]}/confirm/', {
            'razorpay_payment_id': 'pay_1',
            'razorpay_signature': sign(b'order_1|pay_1', KEY_SECRET),
        })
        self.assertEqual(paid.data['status'], 'PAID')

    def customer_cancels(self):
        return self.send(
            CUSTOMER, 'post', f'/api/orders/{self.order.pk}/cancellation/', {'reason': 'OTHER'},
        ).status_code

    def mill_cancels(self):
        return self.send(
            STAFF, 'post', f'/api/staff/orders/{self.order.pk}/cancel/', {'reason': 'OUT_OF_STOCK'},
        ).status_code

    def mill_packs(self):
        return self.send(
            STAFF, 'patch', f'/api/staff/orders/{self.order.pk}/', {'status': 'PACKED'},
        ).status_code

    def mill_refunds_all(self):
        return self.send(
            STAFF, 'post', f'/api/staff/orders/{self.order.pk}/refund/', {'request_key': 'refund-key-1'},
        ).status_code

    def mill_retries(self):
        return self.send(
            STAFF, 'post', f'/api/staff/orders/{self.order.pk}/retry-refund/',
        ).status_code

    def customer_switches_to_cash(self):
        return self.send(
            CUSTOMER, 'post', f'/api/orders/{self.order.pk}/cash-on-delivery/',
        ).status_code

    def razorpay_reports_the_payment(self):
        body = json.dumps({
            'event': 'order.paid', 'payload': {'payment': {'entity': self.razorpay.payments['pay_1']}},
        }).encode()
        return APIClient().generic(
            'POST', '/api/payments/webhooks/razorpay/', body, content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=sign(body, WEBHOOK_SECRET), HTTP_X_RAZORPAY_EVENT_ID='evt_1',
        ).status_code

    def at_the_same_moment(self, *requests):
        """Their answers, after all of them waited for the order's row in this order."""
        with ThreadPoolExecutor() as pool:
            running = []
            with transaction.atomic():
                Order.objects.select_for_update().get(pk=self.order.pk)
                for number, request in enumerate(requests, start=1):
                    running.append(pool.submit(self.on_its_own_connection, request))
                    self.wait_until_blocked(number)
            return [request.result(timeout=30) for request in running]

    @staticmethod
    def on_its_own_connection(request):
        try:
            return request()
        finally:
            connection.close()

    def wait_until_blocked(self, requests):
        give_up_at = time.monotonic() + 10
        blocked = 0
        while blocked != requests:
            self.assertLess(time.monotonic(), give_up_at, f'{blocked} of {requests} are waiting')
            time.sleep(0.02)
            with connection.cursor() as cursor:
                # PostgreSQL shows one transaction the same activity until it is told to look again.
                cursor.execute('SELECT pg_stat_clear_snapshot()')
                cursor.execute(
                    'SELECT count(*) FROM pg_stat_activity '
                    "WHERE wait_event_type = 'Lock' AND datname = current_database()",
                )
                blocked = cursor.fetchone()[0]

    def state(self):
        """The order's status, its stock and every amount Razorpay was asked to send back."""
        self.order.refresh_from_db()
        self.stock.refresh_from_db()
        sent_back = [refund['amount'] for refund in self.razorpay.refunds.values()]
        return self.order.status, self.stock.quantity, sent_back

    def test_pressing_cancel_twice_at_once_refunds_once(self):
        self.pay()
        answers = self.at_the_same_moment(self.customer_cancels, self.customer_cancels)
        self.assertEqual(answers, [200, 200])
        self.assertEqual(self.state(), ('CANCELLED', 10, [42700]))
        self.assertEqual(PaymentRefund.objects.count(), 1)

    def test_the_customer_and_the_mill_cancel_at_once(self):
        self.pay()
        answers = self.at_the_same_moment(self.mill_cancels, self.customer_cancels)
        self.assertEqual(answers, [200, 200])
        self.assertEqual(self.state(), ('CANCELLED', 10, [42700]))
        self.assertEqual(Cancellation.objects.count(), 1)

    def test_packing_and_cancelling_at_once_lets_only_one_happen(self):
        self.pay()
        for first, second in (
            (self.mill_packs, self.customer_cancels), (self.customer_cancels, self.mill_packs),
        ):
            with self.subTest(first=first.__name__):
                answers = self.at_the_same_moment(first, second)
                self.assertEqual(sorted(answers), [200, 400])
                packed = answers[[first, second].index(self.mill_packs)] == 200
                if packed:
                    self.assertEqual(self.state(), ('PACKED', 8, []))
                    self.assertFalse(Cancellation.objects.exists())
                    Order.objects.update(status=Order.Status.PENDING)
                else:
                    self.assertEqual(self.state(), ('CANCELLED', 10, [42700]))
                    self.assertEqual(Cancellation.objects.count(), 1)

    def test_a_full_refund_and_a_cancel_at_once_send_the_money_once(self):
        self.pay()
        self.at_the_same_moment(self.customer_cancels, self.mill_refunds_all)
        self.assertEqual(self.state(), ('CANCELLED', 10, [42700]))

    def test_a_full_refund_that_comes_first_leaves_nothing_for_the_cancel(self):
        self.pay()
        answers = self.at_the_same_moment(self.mill_refunds_all, self.customer_cancels)
        self.assertEqual(answers, [201, 200])
        self.assertEqual(self.state(), ('CANCELLED', 10, [42700]))

    def test_two_retries_at_once_send_a_failed_refund_once(self):
        self.pay()
        self.customer_cancels()
        [key] = self.razorpay.refunds
        self.razorpay.refunds.clear()
        PaymentRefund.objects.filter(idempotency_key=key).update(status='FAILED')
        self.assertEqual(self.at_the_same_moment(self.mill_retries, self.mill_retries), [200, 200])
        self.assertEqual(self.state(), ('CANCELLED', 10, [42700]))

    def test_a_payment_that_arrives_while_the_customer_cancels_goes_back(self):
        self.razorpay.pay('order_1')
        answers = self.at_the_same_moment(self.customer_cancels, self.razorpay_reports_the_payment)
        self.assertEqual(answers, [200, 200])
        self.assertEqual(self.state(), ('CANCELLED', 10, [42700]))

    def test_a_payment_that_arrives_while_the_order_becomes_cash_goes_back(self):
        # Razorpay cannot be asked, so the switch learns of the payment only from its report.
        self.razorpay.pay('order_1')
        self.razorpay.order.payments = self.does_not_answer
        answers = self.at_the_same_moment(
            self.customer_switches_to_cash, self.razorpay_reports_the_payment,
        )
        self.assertEqual(answers, [200, 200])
        self.assertEqual(self.state(), ('PENDING', 8, [42700]))
        self.order.payment.refresh_from_db()
        self.assertEqual((self.order.payment.provider, self.order.payment.status), ('COD', 'PENDING'))

    def test_an_order_being_cancelled_does_not_become_cash(self):
        # Without a started payment nothing else makes the switch wait for the order's row.
        self.order.payment.delete()
        answers = self.at_the_same_moment(self.customer_cancels, self.customer_switches_to_cash)
        self.assertEqual(answers, [200, 400])
        self.assertEqual(self.state(), ('CANCELLED', 10, []))
        self.assertEqual(self.order.payment_method, 'UPI')

    @staticmethod
    def does_not_answer(*_args, **_options):
        raise TimeoutError
