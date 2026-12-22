"""End-to-end journey through the real API: one order from start to finish.

The other suites test each endpoint on its own. This one checks that they fit
together, in the order a real day uses them:

    staff signs in → sets a product's GST rate
    → a customer browses, signs in with a phone code, places an order
    → pays and confirms → sees the order and its tracking
    → staff packs, ships and delivers it → the customer sees it delivered.

It only calls HTTP endpoints (no model shortcuts) after the starting catalogue
is in place, so a broken hand-off between two endpoints fails here even when
each endpoint's own tests pass. It adds tests only; no checkout code changes.
"""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import OtpCode
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from compliance.models import LabReport
from payments.testing import KEY_SECRET, sign, use_fake_razorpay

User = get_user_model()


@override_settings(OTP_ACCEPT_ANY_CODE=False)   # the real code check, whatever DEBUG is locally
class OrderJourneyTests(APITestCase):
    phone = '+919845011111'

    def setUp(self):
        self.razorpay = use_fake_razorpay(self)
        # The starting catalogue: one published product with stock in a cleared lot.
        today = timezone.localdate()
        self.product = Product.objects.create(name='Jaggery Block', is_published=True)
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='VAJ-JRN-BLK-500',
            form=ProductVariant.Form.BLOCK, pack_size_grams=500,
            price=Decimal('180.00'), mrp=Decimal('220.00'),
        )
        batch = Batch.objects.create(
            batch_code='AJ-JOURNEY', manufactured_on=today,
            expires_on=today + timedelta(days=90),
            pressed_kg=Decimal('100.00'), remaining_kg=Decimal('100.00'),
        )
        self.stock = InventoryItem.objects.create(variant=self.variant, batch=batch, quantity=10)
        LabReport.objects.create(
            batch=batch, lab_name='Envirocare', report_date=today, is_cleared=True,
        )
        User.objects.create_user(username='mill', password='journey-pw', is_staff=True)

    # -- helpers ------------------------------------------------------------

    def _as(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')

    def _staff_token(self):
        self.client.credentials()
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'journey-pw'}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        return res.data['token']

    def _customer_token(self):
        self.client.credentials()
        res = self.client.post('/api/auth/otp/request/', {'phone': self.phone}, format='json')
        self.assertIn(res.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED), res.data)
        code = OtpCode.objects.filter(phone=self.phone, is_used=False).first().code
        res = self.client.post('/api/auth/otp/verify/', {
            'phone': self.phone, 'code': code, 'consent_fulfilment': True,
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        return res.data['token']

    def _move(self, staff_token, order_id, new_status):
        self._as(staff_token)
        return self.client.patch(
            f'/api/staff/orders/{order_id}/', {'status': new_status}, format='json',
        )

    # -- the journey --------------------------------------------------------

    def test_an_order_goes_from_gst_rate_to_delivered(self):
        # 1. Staff signs in and sets this product's GST to 12%.
        staff = self._staff_token()
        self._as(staff)
        res = self.client.patch(
            f'/api/staff/products/{self.product.id}/gst-rate/',
            {'gst_rate': '12.00'}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)

        # 2. A visitor sees the product in the public catalogue.
        self.client.credentials()
        res = self.client.get('/api/products/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        listed = res.data['results'] if isinstance(res.data, dict) else res.data
        self.assertIn(self.product.id, [p['id'] for p in listed])

        # 3. The customer signs in with a phone code and places an order for 2.
        customer = self._customer_token()
        self._as(customer)
        res = self.client.post('/api/orders/', {
            'items': [{'variant': self.variant.id, 'quantity': 2}],
            'address': {
                'name': 'Journey Customer', 'phone': self.phone,
                'line': '1 Test Street', 'city': 'Anakapalli',
                'pincode': '531001', 'state': 'Andhra Pradesh',
            },
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        order = res.data
        # 2 × ₹180 = ₹360; under ₹799 so ₹49 shipping; 12% GST on the goods = ₹43.20.
        self.assertEqual(Decimal(order['subtotal']), Decimal('360.00'))
        self.assertEqual(Decimal(order['shipping']), Decimal('49.00'))
        self.assertEqual(Decimal(order['tax']), Decimal('43.20'))
        self.assertEqual(Decimal(order['total']), Decimal('452.20'))
        self.assertEqual(order['status'], 'PENDING')

        # Stock is held for the order.
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 8)

        # 4. Until it is paid the mill is not offered the order. The customer pays (UPI by
        #    default); only the proof from Razorpay marks it paid.
        self.assertEqual(self._move(staff, order['id'], 'PACKED').status_code, 400)
        self._as(customer)
        res = self.client.post('/api/payments/', {'order': order['id']}, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        self.assertEqual(Decimal(res.data['amount']), Decimal('452.20'))   # no COD fee
        self.razorpay.pay(res.data['checkout']['razorpay_order_id'], 'pay_1')
        res = self.client.post(f'/api/payments/{res.data["id"]}/confirm/', {
            'razorpay_payment_id': 'pay_1',
            'razorpay_signature': sign(b'order_1|pay_1', KEY_SECRET),
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.data)
        self.assertEqual(res.data['status'], 'PAID')

        # 5. The customer sees the order and can open its tracking.
        res = self.client.get(f'/api/orders/{order["id"]}/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['code'], order['code'])
        res = self.client.get(f'/api/orders/{order["id"]}/tracking/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        # 6. Staff packs, ships and delivers it; a step backwards is refused.
        for step in ('PACKED', 'SHIPPED', 'DELIVERED'):
            res = self._move(staff, order['id'], step)
            self.assertEqual(res.status_code, status.HTTP_200_OK, (step, res.data))
        res = self._move(staff, order['id'], 'PENDING')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # 7. The customer sees it delivered, with the totals unchanged.
        self._as(customer)
        res = self.client.get(f'/api/orders/{order["id"]}/')
        self.assertEqual(res.data['status'], 'DELIVERED')
        self.assertEqual(Decimal(res.data['total']), Decimal('452.20'))

    def test_a_customer_token_cannot_move_an_order(self):
        customer = self._customer_token()
        self._as(customer)
        res = self.client.post('/api/orders/', {
            'items': [{'variant': self.variant.id, 'quantity': 1}],
            'address': {
                'name': 'Journey Customer', 'phone': self.phone,
                'line': '1 Test Street', 'city': 'Anakapalli',
                'pincode': '531001', 'state': 'Andhra Pradesh',
            },
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.data)
        res = self.client.patch(
            f'/api/staff/orders/{res.data["id"]}/', {'status': 'PACKED'}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
