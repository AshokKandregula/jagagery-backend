"""Staff correct a product and its packs; what was sold or stocked keeps its meaning."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from orders.models import Order, OrderItem

IN_USE = (
    'This pack has stock or orders, so its form and size stay. '
    'Stop selling it and add a new pack instead.'
)


class ProductEditTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        token = self.client.post('/api/staff/auth/login/', {
            'username': 'mill', 'password': 'pw',
        }, format='json').data['token']
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        self.product = Product.objects.create(
            name='Bellam Blok', subtitle='Old', description='Old words', is_published=True,
        )
        self.pack = ProductVariant.objects.create(
            product=self.product, sku='BLK-500', form='BLOCK', pack_size_grams=500,
            price=Decimal('180.00'), mrp=Decimal('200.00'),
        )
        self.url = f'/api/staff/products/{self.product.id}/'

    def edit(self, status=200, **changes):
        response = self.client.patch(self.url, changes, format='json')
        self.assertEqual(response.status_code, status, response.data)
        return response.json()

    def edit_pack(self, status=200, **changes):
        return self.edit(status, variants=[{'id': self.pack.id, **changes}])

    def refused_pack(self, **changes):
        answer = self.edit_pack(400, **changes)
        self.pack.refresh_from_db()
        self.assertEqual((self.pack.price, self.pack.form), (Decimal('180.00'), 'BLOCK'))
        return answer['variants'][0]

    def use_the_pack(self):
        today = timezone.localdate()
        batch = Batch.objects.create(
            batch_code='LOT-1', manufactured_on=today, expires_on=today + timedelta(days=90),
        )
        return InventoryItem.objects.create(variant=self.pack, batch=batch, quantity=5)

    def test_the_store_shows_the_new_words_and_price(self):
        self.edit(
            name='Bellam Block', subtitle='New', description='New words', gst_rate='12',
            variants=[{'id': self.pack.id, 'price': '190.50', 'mrp': '210.00'}],
        )

        shown = APIClient().get(f'/api/products/{self.product.id}/').json()
        self.assertEqual(
            [shown[field] for field in ('name', 'subtitle', 'description', 'gst_rate')],
            ['Bellam Block', 'New', 'New words', '12.00'],
        )
        [pack] = shown['variants']
        self.assertEqual((pack['price'], pack['mrp'], pack['sku']), ('190.50', '210.00', 'BLK-500'))

    def test_only_the_fields_sent_change(self):
        self.edit(name='Bellam Block')

        self.product.refresh_from_db()
        self.assertEqual(self.product.name, 'Bellam Block')
        self.assertEqual(self.product.description, 'Old words')
        self.assertTrue(self.product.is_published)

    def test_an_order_keeps_the_price_it_was_placed_at(self):
        customer = Customer.objects.create(phone='+919000000001')
        order = Order.objects.create(customer=customer, total=Decimal('180.00'))
        line = OrderItem.objects.create(
            order=order, variant=self.pack, quantity=1, unit_price=Decimal('180.00'),
            line_total=Decimal('180.00'),
        )

        self.edit_pack(price='150.00')

        line.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual((line.unit_price, order.total), (Decimal('180.00'), Decimal('180.00')))

    def test_a_new_pack_is_added_and_the_others_stay(self):
        self.edit(variants=[{
            'form': 'POWDER', 'pack_size_grams': 250, 'price': '95.00', 'mrp': '110.00',
        }])

        packs = self.product.variants.order_by('pack_size_grams')
        self.assertEqual([(pack.form, pack.pack_size_grams) for pack in packs],
                         [('POWDER', 250), ('BLOCK', 500)])
        self.assertIsNone(packs[0].sku)

    def test_a_new_pack_needs_its_form_size_and_prices(self):
        answer = self.edit(400, variants=[{'price': '95.00'}])

        self.assertEqual(answer['variants'], [{
            'form': ['This field is required.'], 'pack_size_grams': ['This field is required.'],
            'mrp': ['This field is required.'],
        }])

    def test_the_price_may_not_pass_the_mrp_that_is_already_there(self):
        self.assertEqual(self.refused_pack(price='200.01'),
                         {'mrp': ['Must be greater than or equal to price.']})
        self.assertEqual(self.refused_pack(mrp='179.99'),
                         {'mrp': ['Must be greater than or equal to price.']})

    def test_a_wrong_price_is_refused(self):
        for price in ('0', '-5', 'free', '1.005'):
            with self.subTest(price=price):
                self.assertIn('price', self.refused_pack(price=price))

    def test_nothing_is_saved_when_one_pack_is_wrong(self):
        self.edit(400, name='Bellam Block', variants=[
            {'id': self.pack.id, 'price': '100.00'}, {'price': 'free'},
        ])

        self.product.refresh_from_db()
        self.pack.refresh_from_db()
        self.assertEqual((self.product.name, self.pack.price), ('Bellam Blok', Decimal('180.00')))

    def test_an_unused_pack_can_change_its_form_and_size(self):
        self.edit_pack(form='CUBES', pack_size_grams=400)

        self.pack.refresh_from_db()
        self.assertEqual((self.pack.form, self.pack.pack_size_grams), ('CUBES', 400))

    def test_a_pack_with_stock_keeps_its_form_and_size(self):
        self.use_the_pack()

        self.assertEqual(self.refused_pack(form='CUBES'), {'form': [IN_USE]})
        self.assertEqual(self.refused_pack(pack_size_grams=400), {'pack_size_grams': [IN_USE]})
        self.edit_pack(form='BLOCK', pack_size_grams=500, price='170.00')

    def test_a_pack_that_was_ordered_keeps_its_form_and_size(self):
        customer = Customer.objects.create(phone='+919000000001')
        OrderItem.objects.create(
            order=Order.objects.create(customer=customer), variant=self.pack, quantity=1,
            unit_price=Decimal('180.00'), line_total=Decimal('180.00'),
        )

        self.assertEqual(self.refused_pack(pack_size_grams=400), {'pack_size_grams': [IN_USE]})

    def test_a_sku_is_used_once(self):
        other = Product.objects.create(name='Other')
        ProductVariant.objects.create(
            product=other, sku='PWD-250', form='POWDER', pack_size_grams=250,
            price=Decimal('95.00'), mrp=Decimal('110.00'),
        )
        taken = {'sku': ['This SKU is already used.']}

        self.assertEqual(self.refused_pack(sku='PWD-250'), taken)
        self.edit_pack(sku='BLK-500')   # its own
        new = {'form': 'BLOCK', 'pack_size_grams': 1000, 'price': '1.00', 'mrp': '1.00'}
        answer = self.edit(400, variants=[{**new, 'sku': 'NEW-1'}, {**new, 'sku': ' NEW-1 '}])
        self.assertEqual(answer['variants'], [{}, {'sku': ['Each provided SKU must be unique.']}])

    def test_a_sku_taken_by_another_request_meanwhile_is_refused(self):
        with patch('staff.product_edit.ProductVariant.save', side_effect=IntegrityError):
            with patch('staff.product_edit.sku_is_taken', side_effect=[False, True]):
                self.assertEqual(self.refused_pack(sku='PWD-250'),
                                 {'sku': ['This SKU is already used.']})

    def test_a_pack_of_another_product_is_refused(self):
        other = Product.objects.create(name='Other')
        pack = ProductVariant.objects.create(
            product=other, form='POWDER', pack_size_grams=250, price=Decimal('95.00'),
            mrp=Decimal('110.00'),
        )

        answer = self.edit(400, variants=[{'id': pack.id, 'price': '1.00'}])

        self.assertEqual(answer['variants'], [{'id': ['This pack is not part of this product.']}])
        pack.refresh_from_db()
        self.assertEqual(pack.price, Decimal('95.00'))

    def test_a_published_product_keeps_a_pack_on_sale(self):
        message = {'variants': ['A published product needs at least one pack on sale.']}
        self.assertEqual(self.edit_pack(400, is_active=False), message)

        self.edit(variants=[
            {'id': self.pack.id, 'is_active': False},
            {'form': 'CUBES', 'pack_size_grams': 400, 'price': '220.00', 'mrp': '250.00'},
        ])
        self.pack.refresh_from_db()
        self.assertFalse(self.pack.is_active)

    def test_a_draft_may_stop_its_last_pack(self):
        Product.objects.update(is_published=False)

        self.edit_pack(is_active=False)

        self.pack.refresh_from_db()
        self.assertFalse(self.pack.is_active)

    def test_an_empty_name_and_a_wrong_rate_are_refused(self):
        self.assertIn('name', self.edit(400, name=' '))
        self.assertEqual(self.edit(400, gst_rate='28.01'),
                         {'gst_rate': ['GST rate must be between 0 and 28.']})

    def test_publication_rating_and_reviews_cannot_be_set_here(self):
        self.edit(is_published=False, rating='5.0', review_count=99)

        self.product.refresh_from_db()
        self.assertTrue(self.product.is_published)
        self.assertEqual((self.product.rating, self.product.review_count), (Decimal('0.0'), 0))

    def test_only_staff_may_edit(self):
        AuthToken.objects.create(
            key='c' * 40, customer=Customer.objects.create(phone='+919000000002'),
        )
        for token, code in ({'HTTP_AUTHORIZATION': f'Token {"c" * 40}'}, 403), ({}, 401):
            self.client.credentials(**token)
            with self.subTest(code=code):
                self.edit(code, name='Taken over')
        self.product.refresh_from_db()
        self.assertEqual(self.product.name, 'Bellam Blok')
