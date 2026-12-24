"""A fake Razorpay for tests. It answers like the SDK client and never opens a connection."""

import hashlib
import hmac
import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from razorpay.errors import ServerError
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from orders.models import Order

KEY_ID = 'test-key-id'
KEY_SECRET = 'test-key-secret'
WEBHOOK_SECRET = 'test-webhook-secret'

RAZORPAY_TEST_SETTINGS = {
    'RAZORPAY_KEY_ID': KEY_ID,
    'RAZORPAY_KEY_SECRET': KEY_SECRET,
    'RAZORPAY_WEBHOOK_SECRET': WEBHOOK_SECRET,
    'RAZORPAY_WEBHOOK_SECRET_PREVIOUS': '',
    'RAZORPAY_CURRENCY': 'INR',
}


def sign(message, secret):
    """The HMAC-SHA256 Razorpay would send for these bytes."""
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


class FakeRazorpay:
    """Holds orders, payments and refunds in memory.

    Set `error` to make every call raise it, or `loses_answers` to let it act and then
    never tell us.
    """

    def __init__(self):
        self.orders = {}
        self.payments = {}
        self.refunds = {}
        self.error = None
        self.loses_answers = False
        self.order = SimpleNamespace(
            create=self._create_order, payments=self._order_payments, all=self._all_orders,
        )
        self.payment = SimpleNamespace(
            fetch=self._fetch_payment, refund=self._refund,
            fetch_multiple_refund=self._payment_refunds,
        )

    def pay(self, razorpay_order_id, payment_id='pay_1', **changes):
        """A customer tried to pay: Razorpay now knows this payment."""
        self.payments[payment_id] = {
            'id': payment_id,
            'order_id': razorpay_order_id,
            'amount': self.orders[razorpay_order_id]['amount'],
            'currency': 'INR',
            'status': 'captured',
            'captured': True,
            'method': 'upi',
            'vpa': 'lakshmi.k@okbank',
            'email': 'lakshmi@example.com',
            'contact': '+919000000001',
            'error_code': None,
            **changes,
        }
        return self.payments[payment_id]

    def finish_refund(self, key, status='processed'):
        """The bank finished a refund; a payment refunded in full changes its status."""
        refund = self.refunds[key]
        refund['status'] = status
        payment = self.payments[refund['payment_id']]
        payment['amount_refunded'] = sum(
            r['amount'] for r in self.refunds.values()
            if r['payment_id'] == payment['id'] and r['status'] != 'failed'
        )
        is_all = payment['amount_refunded'] == payment['amount']
        payment['status'] = 'refunded' if is_all else 'captured'
        return {'payment': payment, 'refund': refund}

    def _answer(self, value):
        if self.error is not None:
            raise self.error
        return value

    def _create_order(self, data, **_options):
        order = {'id': f'order_{len(self.orders) + 1}', **data}
        self._answer(None)
        self.orders[order['id']] = order
        return order

    def _all_orders(self, data, **_options):
        return self._answer({'items': list(self.orders.values())[:data['count']]})

    def _order_payments(self, order_id, **_options):
        items = [p for p in self.payments.values() if p['order_id'] == order_id]
        return self._answer({'items': items})

    def _fetch_payment(self, payment_id, **_options):
        return self._answer(self.payments.get(payment_id))

    def _refund(self, payment_id, data, headers, **_options):
        self._answer(None)
        key = headers['X-Refund-Idempotency']
        if key not in self.refunds:
            self.refunds[key] = {
                'id': f'rfnd_{len(self.refunds) + 1}', 'payment_id': payment_id,
                'status': 'pending', 'created_at': len(self.refunds) + 1, **data,
            }
        if self.loses_answers:
            raise ServerError('timeout')
        return self.refunds[key]

    def _payment_refunds(self, payment_id, **_options):
        items = [r for r in reversed(self.refunds.values()) if r['payment_id'] == payment_id]
        return self._answer({'items': items})


def use_fake_razorpay(test):
    """Put a fake Razorpay in place until this test ends."""
    fake = FakeRazorpay()
    test.enterContext(patch('payments.gateway.get_client', return_value=fake))
    test.enterContext(override_settings(**RAZORPAY_TEST_SETTINGS))
    return fake


class RazorpayTestCase(APITestCase):
    """A signed-in customer, one pack in stock and a fake Razorpay. Holds no tests itself."""

    def setUp(self):
        self.razorpay = use_fake_razorpay(self)

        self.customer = Customer.objects.create(phone='+919000000001')
        AuthToken.objects.create(key='c' * 40, customer=self.customer)
        self.sign_in()

        today = timezone.localdate()
        product = Product.objects.create(name='Jaggery Block', is_published=True)
        self.variant = ProductVariant.objects.create(
            product=product, form=ProductVariant.Form.BLOCK, pack_size_grams=500,
            price=Decimal('180.00'), mrp=Decimal('220.00'),
        )
        batch = Batch.objects.create(
            batch_code='AJ-PAY', manufactured_on=today, expires_on=today + timedelta(days=90),
        )
        self.stock = InventoryItem.objects.create(variant=self.variant, batch=batch, quantity=10)

    def sign_in(self, key='c' * 40):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {key}')

    def place_order(self, method='UPI', quantity=2, coupon=''):
        """2 x 180 = 360 goods + 49 shipping + 5% GST 18 = 427.00."""
        response = self.client.post('/api/orders/', {
            'items': [{'variant': self.variant.id, 'quantity': quantity}],
            'address': {
                'name': 'Test Customer', 'phone': '+919000000001', 'line': '1 Test Street',
                'city': 'Anakapalli', 'pincode': '531001', 'state': 'Andhra Pradesh',
            },
            'payment_method': method, 'coupon': coupon,
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return Order.objects.get(pk=response.data['id'])

    def start(self, order):
        return self.client.post('/api/payments/', {'order': order.id}, format='json')

    def confirm(self, payment_id, razorpay_payment_id='pay_1', signature=None, order_id='order_1'):
        proof = sign(f'{order_id}|{razorpay_payment_id}'.encode(), KEY_SECRET)
        return self.client.post(f'/api/payments/{payment_id}/confirm/', {
            'razorpay_payment_id': razorpay_payment_id,
            'razorpay_signature': proof if signature is None else signature,
        }, format='json')

    def place_paid_order(self):
        order = self.place_order()
        payment_id = self.start(order).data['id']
        self.razorpay.pay('order_1')
        self.assertEqual(self.confirm(payment_id).data['status'], 'PAID')
        order.refresh_from_db()
        return order

    def deliver(self, event, entities, event_id='evt_1', secret=WEBHOOK_SECRET):
        """Razorpay calls our webhook with a signed raw body and no sign-in."""
        body = json.dumps({
            'event': event,
            'payload': {name: {'entity': entity} for name, entity in entities.items()},
        }).encode()
        self.client.credentials()
        response = self.client.generic(
            'POST', '/api/payments/webhooks/razorpay/', body, content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=sign(body, secret), HTTP_X_RAZORPAY_EVENT_ID=event_id,
        )
        self.sign_in()
        return response
