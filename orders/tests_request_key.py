"""Placing the same order twice gives one order: the reply to the first try may be lost."""

from datetime import timedelta
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant

from .models import Coupon, Order

KEY = 'web-0123456789abcdef'
ADDRESS = {
    'name': 'Test Customer', 'phone': '+919000000001', 'line': '1 Test Street',
    'city': 'Anakapalli', 'pincode': '531001', 'state': 'Andhra Pradesh',
}


class RequestKeyTests(APITestCase):
    def setUp(self):
        self.customer = Customer.objects.create(phone='+919000000001')
        AuthToken.objects.create(key='c' * 40, customer=self.customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {"c" * 40}')
        today = timezone.localdate()
        product = Product.objects.create(name='Jaggery Block', is_published=True)
        self.small, self.large = (
            ProductVariant.objects.create(
                product=product, form=ProductVariant.Form.BLOCK, pack_size_grams=grams,
                price=price, mrp=price,
            ) for grams, price in ((500, Decimal('180.00')), (1000, Decimal('340.00')))
        )
        # Three packs of the small size, in two lots: an order of two has two lines.
        for number, quantity in ((1, 1), (2, 2)):
            lot = Batch.objects.create(
                batch_code=f'AJ-{number}', manufactured_on=today - timedelta(days=number),
                expires_on=today + timedelta(days=90),
            )
            InventoryItem.objects.create(variant=self.small, batch=lot, quantity=quantity)
        InventoryItem.objects.create(variant=self.large, batch=lot, quantity=5)
        Coupon.objects.create(code='HARVEST10', percent_off=10)

    def place(self, key=KEY, **changes):
        body = {
            'items': [{'variant': self.small.id, 'quantity': 2}],
            'address': ADDRESS,
            'payment_method': 'COD', 'coupon': 'HARVEST10', **changes,
        }
        if key is not None:
            body['request_key'] = key
        return self.client.post('/api/orders/', body, format='json')

    def packs_left(self):
        return sum(InventoryItem.objects.filter(variant=self.small).values_list('quantity', flat=True))

    def test_the_same_order_sent_twice_is_one_order_and_takes_stock_once(self):
        first, again = self.place(), self.place()
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(again.data, first.data)
        self.assertEqual((Order.objects.count(), self.packs_left()), (1, 1))

    def test_the_first_order_comes_back_after_its_stock_and_coupon_are_gone(self):
        first = self.place()
        InventoryItem.objects.update(quantity=0)
        Coupon.objects.update(is_active=False)
        again = self.place()
        self.assertEqual((again.status_code, again.data['id']), (200, first.data['id']))

    def test_small_differences_in_writing_are_still_the_same_order(self):
        first = self.place()
        again = self.place(
            coupon=' harvest10 ',
            items=[{'variant': self.small.id, 'quantity': 1}, {'variant': self.small.id, 'quantity': 1}],
        )
        self.assertEqual((again.status_code, again.data['id']), (200, first.data['id']))

    def test_a_key_used_with_other_details_is_refused_and_places_nothing(self):
        self.place()
        for change in (
            {'items': [{'variant': self.small.id, 'quantity': 1}]},
            {'items': [{'variant': self.large.id, 'quantity': 2}]},
            {'items': [{'variant': self.small.id, 'quantity': 2}, {'variant': self.large.id, 'quantity': 1}]},
            {'address': {**ADDRESS, 'line': '2 Other Street'}},
            {'payment_method': 'UPI'},
            {'coupon': ''},
        ):
            with self.subTest(change=change):
                refused = self.place(**change)
                self.assertEqual(refused.status_code, 409)
                self.assertIn('Look at your orders', refused.data['detail'])
        self.assertEqual((Order.objects.count(), self.packs_left()), (1, 1))

    def test_a_cancelled_order_is_not_given_back_as_if_it_were_coming(self):
        self.place()
        Order.objects.update(status=Order.Status.CANCELLED)
        refused = self.place()
        self.assertEqual(refused.status_code, 409)
        self.assertIn('was cancelled', refused.data['detail'])
        self.assertEqual(Order.objects.count(), 1)

    def test_every_part_of_the_address_counts(self):
        self.place()
        for part in ADDRESS:
            with self.subTest(part=part):
                self.assertEqual(self.place(address={**ADDRESS, part: '531002'}).status_code, 409)

    def test_a_new_key_places_a_new_order(self):
        self.place(items=[{'variant': self.small.id, 'quantity': 1}])
        again = self.place(key='web-another-key-1', items=[{'variant': self.small.id, 'quantity': 1}])
        self.assertEqual((again.status_code, Order.objects.count()), (201, 2))

    def test_the_same_key_of_another_customer_is_their_own_order(self):
        first = self.place(items=[{'variant': self.small.id, 'quantity': 1}])
        other = Customer.objects.create(phone='+919000000002')
        AuthToken.objects.create(key='d' * 40, customer=other)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {"d" * 40}')
        theirs = self.place(items=[{'variant': self.small.id, 'quantity': 1}])
        self.assertEqual(theirs.status_code, 201)
        self.assertNotEqual(theirs.data['id'], first.data['id'])

    def test_without_a_key_every_request_is_an_order_as_before(self):
        one_pack = {'items': [{'variant': self.small.id, 'quantity': 1}]}
        codes = [self.place(key=None, **one_pack).status_code for _ in range(2)]
        codes.append(self.place(key='', **one_pack).status_code)
        self.assertEqual((codes, Order.objects.count()), ([201, 201, 201], 3))

    def test_a_refused_order_leaves_its_key_free(self):
        refused = self.place(items=[{'variant': self.small.id, 'quantity': 9}])
        self.assertIn('enough sellable stock', str(refused.data))
        self.assertEqual((refused.status_code, Order.objects.count(), self.packs_left()), (400, 0, 3))
        self.assertEqual(self.place().status_code, 201)

    def test_a_malformed_key_is_refused(self):
        for key in ('short', 'x' * 41, 'has a space in it', ['a' * 12], {'a': 1}):
            with self.subTest(key=key):
                refused = self.place(key=key)
                self.assertEqual(refused.status_code, 400)
                self.assertIn('request_key', refused.data)
        self.assertEqual(Order.objects.count(), 0)

    def test_a_repeat_that_cannot_be_read_is_refused(self):
        self.place()
        refused = self.place(items='two blocks')
        self.assertEqual((refused.status_code, list(refused.data)), (400, ['items']))
        self.assertEqual((Order.objects.count(), self.packs_left()), (1, 1))

    def test_the_database_itself_refuses_a_second_order_for_a_key(self):
        order = Order.objects.get(pk=self.place().data['id'])
        with self.assertRaises(IntegrityError), transaction.atomic():
            Order.objects.create(customer=self.customer, request_key=order.request_key)
