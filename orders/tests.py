"""Tests for the checkout backbone: addresses, coupons, orders, totals."""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from compliance.models import LabReport

from .models import Coupon, Order


class CheckoutTestBase(APITestCase):
    """Shared setup: a logged-in customer and a published product with a variant."""

    def setUp(self):
        self.customer = Customer.objects.create(phone='+919845022319', name='Ananya')
        self.token = AuthToken.objects.create(key='t' * 40, customer=self.customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')

        self.product = Product.objects.create(name='Jaggery Block', is_published=True)
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='VAJ-SUG-BLK-500',
            form=ProductVariant.Form.BLOCK, pack_size_grams=500,
            price=Decimal('180.00'), mrp=Decimal('220.00'),
        )
        today = timezone.localdate()
        self.batch = Batch.objects.create(
            batch_code='AJ-CHECKOUT',
            manufactured_on=today,
            expires_on=today + timedelta(days=90),
            pressed_kg=Decimal('100.00'),
            remaining_kg=Decimal('100.00'),
        )
        InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=100,
        )
        LabReport.objects.create(
            batch=self.batch,
            lab_name='Envirocare',
            report_date=today,
            is_cleared=True,
        )
        self.address = {
            'name': 'Ananya Sharma', 'phone': '+919845022319',
            'line': '401, Brigade Meadows', 'city': 'Bengaluru',
            'pincode': '560062', 'state': 'Karnataka',
        }

    def _order_payload(self, quantity=2, coupon=None, method=None):
        payload = {
            'items': [{'variant': self.variant.id, 'quantity': quantity}],
            'address': self.address,
        }
        if coupon is not None:
            payload['coupon'] = coupon
        if method is not None:
            payload['payment_method'] = method
        return payload


class OrderCreationTests(CheckoutTestBase):
    url = '/api/orders/'

    def test_requires_authentication(self):
        self.client.credentials()   # drop the token
        response = self.client.post(self.url, self._order_payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_creates_order_with_server_computed_totals(self):
        # 2 × ₹180 = ₹360 subtotal; below ₹799 so ₹49 shipping; no coupon.
        # GST at the default 5% on the goods adds ₹18 → ₹427 (was ₹409 before GST).
        response = self.client.post(self.url, self._order_payload(quantity=2), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data['subtotal']), Decimal('360.00'))
        self.assertEqual(Decimal(response.data['shipping']), Decimal('49.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('427.00'))
        self.assertTrue(response.data['code'].startswith('VAJ-'))
        self.assertEqual(len(response.data['items']), 1)

    def test_ignores_client_supplied_prices(self):
        """Even if the client lies about price, the server uses the DB price."""
        payload = self._order_payload(quantity=1)
        payload['items'][0]['unit_price'] = '1.00'   # malicious/incorrect — must be ignored
        response = self.client.post(self.url, payload, format='json')
        self.assertEqual(Decimal(response.data['subtotal']), Decimal('180.00'))

    def test_free_shipping_over_threshold(self):
        # 5 × ₹180 = ₹900 ≥ ₹799 → free shipping. Plus 5% GST (₹45) → ₹945.
        response = self.client.post(self.url, self._order_payload(quantity=5), format='json')
        self.assertEqual(Decimal(response.data['shipping']), Decimal('0.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('945.00'))

    def test_coupon_percentage_discount(self):
        Coupon.objects.create(code='HARVEST10', percent_off=10)
        # 5 × ₹180 = ₹900; 10% = ₹90 off; free shipping → ₹810 of goods.
        # GST is charged on the discounted value: 5% of ₹810 = ₹40.50 → total ₹850.50.
        response = self.client.post(
            self.url, self._order_payload(quantity=5, coupon='HARVEST10'), format='json',
        )
        self.assertEqual(Decimal(response.data['discount']), Decimal('90.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('850.50'))
        self.assertEqual(response.data['coupon_code'], 'HARVEST10')

    def test_unknown_coupon_is_rejected(self):
        response = self.client.post(
            self.url, self._order_payload(coupon='NOPE'), format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_order_unpublished_product(self):
        self.product.is_published = False
        self.product.save(update_fields=['is_published'])
        response = self.client.post(self.url, self._order_payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_empty_items_rejected(self):
        payload = {'items': [], 'address': self.address}
        response = self.client.post(self.url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class OrderVisibilityTests(CheckoutTestBase):
    def test_customer_only_sees_own_orders(self):
        # An order belonging to someone else must not appear in my list.
        other = Customer.objects.create(phone='+910000000000')
        Order.objects.create(
            customer=other, ship_name='X', ship_phone='0', ship_line='y',
            ship_city='z', ship_pincode='000000', ship_state='NA',
        )
        self.client.post('/api/orders/', self._order_payload(), format='json')

        response = self.client.get('/api/orders/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)   # only my own order


class CouponModelTests(APITestCase):
    def test_discount_capped_at_subtotal(self):
        coupon = Coupon.objects.create(code='HUGE', amount_off=Decimal('500'))
        self.assertEqual(coupon.discount_for(Decimal('180.00')), Decimal('180.00'))

    def test_inactive_coupon_gives_no_discount(self):
        coupon = Coupon.objects.create(code='OFF', percent_off=10, is_active=False)
        self.assertEqual(coupon.discount_for(Decimal('1000.00')), Decimal('0.00'))

    def test_min_subtotal_not_met(self):
        coupon = Coupon.objects.create(
            code='BIG', percent_off=10, min_subtotal=Decimal('500'),
        )
        self.assertEqual(coupon.discount_for(Decimal('400.00')), Decimal('0.00'))
