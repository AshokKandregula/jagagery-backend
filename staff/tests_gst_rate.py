"""Tests for staff control of a product's GST rate, and GST on the staff order view."""

from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Product, ProductVariant
from orders.models import Order

RANGE_MESSAGE = 'GST rate must be between 0 and 28.'


class StaffGstRateTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        res = self.client.post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')
        self.product = Product.objects.create(name='Sugarcane Jaggery')
        ProductVariant.objects.create(
            product=self.product, form=ProductVariant.Form.BLOCK,
            pack_size_grams=500, price='100.00', mrp='110.00',
        )
        self.url = f'/api/staff/products/{self.product.id}/gst-rate/'

    # --- the gst-rate action ---------------------------------------------------

    def test_staff_can_set_a_products_rate(self):
        res = self.client.patch(self.url, {'gst_rate': '12'}, format='json')

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['gst_rate'], '12.00')
        self.assertEqual(res.data['id'], self.product.id)
        self.product.refresh_from_db()
        self.assertEqual(self.product.gst_rate, Decimal('12.00'))

    def test_boundaries_are_allowed(self):
        for rate in ('0', '28', '2.5'):
            res = self.client.patch(self.url, {'gst_rate': rate}, format='json')
            self.assertEqual(res.status_code, 200, rate)

    def test_rate_above_28_is_rejected(self):
        res = self.client.patch(self.url, {'gst_rate': '28.01'}, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.data['gst_rate'], [RANGE_MESSAGE])
        self.product.refresh_from_db()
        self.assertEqual(self.product.gst_rate, Decimal('5.00'))

    def test_negative_rate_is_rejected(self):
        res = self.client.patch(self.url, {'gst_rate': '-1'}, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.data['gst_rate'], [RANGE_MESSAGE])

    def test_non_numeric_and_missing_rates_are_rejected(self):
        self.assertEqual(
            self.client.patch(self.url, {'gst_rate': 'lots'}, format='json').status_code, 400,
        )
        self.assertEqual(self.client.patch(self.url, {}, format='json').status_code, 400)

    def test_rate_with_more_than_two_decimals_is_rejected(self):
        # Added by QA: the admin console sends the rate as typed and relies on this.
        res = self.client.patch(self.url, {'gst_rate': '5.555'}, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertIn('gst_rate', res.data)
        self.product.refresh_from_db()
        self.assertEqual(self.product.gst_rate, Decimal('5.00'))

    def test_action_changes_only_the_rate(self):
        res = self.client.patch(
            self.url, {'gst_rate': '12', 'name': 'Hacked', 'is_published': True}, format='json',
        )

        self.assertEqual(res.status_code, 200)
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, 'Sugarcane Jaggery')
        self.assertFalse(self.product.is_published)

    def test_signed_out_caller_is_refused(self):
        self.client.credentials()
        self.assertEqual(
            self.client.patch(self.url, {'gst_rate': '12'}, format='json').status_code, 401,
        )

    def test_customer_token_is_forbidden(self):
        customer = Customer.objects.create(phone='+919800000009', name='Buyer')
        token = AuthToken.objects.create(key='c' * 40, customer=customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        self.assertEqual(
            self.client.patch(self.url, {'gst_rate': '12'}, format='json').status_code, 403,
        )

    def test_unknown_product_is_404(self):
        res = self.client.patch('/api/staff/products/999999/gst-rate/', {'gst_rate': '5'}, format='json')
        self.assertEqual(res.status_code, 404)

    # --- staff reads and create ------------------------------------------------

    def test_staff_product_list_shows_the_rate(self):
        res = self.client.get('/api/staff/products/')
        self.assertEqual(res.data[0]['gst_rate'], '5.00')

    def _create_payload(self, **extra):
        return {
            'name': 'Palm Jaggery', 'jaggery_type': 'PALM', 'subtitle': '', 'description': '',
            'variants': [{'form': 'BLOCK', 'pack_size_grams': 500, 'price': '120.00', 'mrp': '130.00'}],
            **extra,
        }

    def test_create_without_a_rate_uses_five_percent(self):
        res = self.client.post('/api/staff/products/', self._create_payload(), format='json')

        self.assertEqual(res.status_code, 201)
        self.assertEqual(Product.objects.get(name='Palm Jaggery').gst_rate, Decimal('5.00'))

    def test_create_with_a_rate_stores_it(self):
        res = self.client.post(
            '/api/staff/products/', self._create_payload(gst_rate='12'), format='json',
        )

        self.assertEqual(res.status_code, 201)
        self.assertEqual(Product.objects.get(name='Palm Jaggery').gst_rate, Decimal('12.00'))

    def test_create_with_an_invalid_rate_is_rejected(self):
        res = self.client.post(
            '/api/staff/products/', self._create_payload(gst_rate='40'), format='json',
        )

        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.data['gst_rate'], [RANGE_MESSAGE])
        self.assertFalse(Product.objects.filter(name='Palm Jaggery').exists())

    def test_staff_order_view_includes_gst(self):
        customer = Customer.objects.create(phone='+919800000010', name='Buyer')
        order = Order.objects.create(
            customer=customer, ship_name='A', ship_phone='1', ship_line='x',
            ship_city='y', ship_pincode='1', ship_state='z',
            subtotal=Decimal('360.00'), shipping=Decimal('49.00'),
            tax=Decimal('18.00'), total=Decimal('427.00'),
        )

        res = self.client.get(f'/api/staff/orders/{order.id}/')

        self.assertEqual(res.status_code, 200)
        self.assertEqual(Decimal(res.data['tax']), Decimal('18.00'))


class GstRateContractTests(APITestCase):
    """Review finding B3: the published contract must describe the action truthfully."""

    def setUp(self):
        from drf_spectacular.generators import SchemaGenerator
        schema = SchemaGenerator().get_schema(request=None, public=True)
        self.operation = schema['paths']['/api/staff/products/{id}/gst-rate/']['patch']
        self.components = schema['components']['schemas']

    def _resolve(self, node):
        if '$ref' in node:
            return self.components[node['$ref'].split('/')[-1]]
        return node

    def test_the_request_body_requires_gst_rate(self):
        body = self._resolve(
            self.operation['requestBody']['content']['application/json']['schema'],
        )
        self.assertIn('gst_rate', body.get('required', []))

    def test_error_responses_are_documented(self):
        for code in ('200', '400', '401', '403'):
            self.assertIn(code, self.operation['responses'])

    def test_the_400_body_is_a_list_of_messages_for_gst_rate(self):
        error = self._resolve(
            self.operation['responses']['400']['content']['application/json']['schema'],
        )
        self.assertEqual(error['properties']['gst_rate']['type'], 'array')
