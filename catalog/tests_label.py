"""Tests for the label facts of a product in the public catalog."""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from .models import Batch, InventoryItem, OrganicCertificate, Product, ProductVariant
from .organic import NOT_CERTIFIED_MESSAGE, says_organic
from .unit_price import price_per_kg


def make_product(name='Bellam Block', certified_for_days=None, **fields):
    product = Product.objects.create(name=name, is_published=True, **fields)
    ProductVariant.objects.create(
        product=product, form=ProductVariant.Form.BLOCK, pack_size_grams=400,
        price='150.00', mrp='165.00',
    )
    if certified_for_days is not None:
        OrganicCertificate.objects.create(
            product=product, number='TEST-1', certifier='Test Certifier',
            valid_until_on=timezone.localdate() + timedelta(days=certified_for_days),
        )
    return product


class SaysOrganicTests(SimpleTestCase):
    def test_finds_the_word_in_any_text_and_case(self):
        for text in ('Organic jaggery', 'Our ORGANIC block', 'organically grown', 'non-organic'):
            self.assertTrue(says_organic('Plain', text), text)

    def test_leaves_other_words_alone(self):
        for text in ('', 'Inorganic salts', 'Organ pipe', 'Natural jaggery'):
            self.assertFalse(says_organic(text), text)


class PricePerKgTests(SimpleTestCase):
    def test_scales_the_price_to_one_kilogram(self):
        self.assertEqual(price_per_kg(Decimal('150.00'), 400), Decimal('375.00'))
        self.assertEqual(price_per_kg(Decimal('340.00'), 1000), Decimal('340.00'))

    def test_rounds_half_up_to_the_paisa(self):
        # 100.01 / 0.8 = 125.0125 and 100.02 / 0.8 = 125.025
        self.assertEqual(price_per_kg(Decimal('100.01'), 800), Decimal('125.01'))
        self.assertEqual(price_per_kg(Decimal('100.02'), 800), Decimal('125.03'))

    def test_a_pack_without_a_weight_has_no_unit_price(self):
        self.assertIsNone(price_per_kg(Decimal('100.00'), 0))


class PublicLabelFactsTests(TestCase):
    def shown(self, product):
        return self.client.get(f'/api/products/{product.id}/')

    def test_a_complete_product_shows_its_facts(self):
        product = make_product(country_of_origin='India', certified_for_days=30)

        body = self.shown(product).json()

        self.assertEqual(body['country_of_origin'], 'India')
        self.assertEqual(body['organic_certificate'], {
            'number': 'TEST-1', 'certifier': 'Test Certifier',
            'valid_until_on': (timezone.localdate() + timedelta(days=30)).isoformat(),
        })
        self.assertEqual(body['variants'][0]['unit_price_per_kg'], '375.00')

    def test_missing_facts_are_empty_not_guessed(self):
        body = self.shown(make_product()).json()

        self.assertEqual(body['country_of_origin'], '')
        self.assertIsNone(body['organic_certificate'])

    def test_a_certificate_counts_through_its_last_day(self):
        self.assertIsNotNone(
            self.shown(make_product(certified_for_days=0)).json()['organic_certificate'],
        )
        self.assertIsNone(
            self.shown(make_product(certified_for_days=-1)).json()['organic_certificate'],
        )

    def test_a_product_that_says_organic_needs_a_valid_certificate_to_be_shown(self):
        for field in ('name', 'subtitle', 'description'):
            text = {'name': 'Plain', field: 'Pure organic bellam'}
            self.assertEqual(self.shown(make_product(**text)).status_code, 404, field)
            expired = make_product(**text, certified_for_days=-1)
            self.assertEqual(self.shown(expired).status_code, 404, field)
            certified = make_product(**text, certified_for_days=0)
            self.assertEqual(self.shown(certified).status_code, 200, field)

    def test_the_list_leaves_out_only_the_unproven_claim(self):
        make_product(name='Organic Block')
        make_product(name='Plain Block', description='Holds inorganic salts')

        names = [row['name'] for row in self.client.get('/api/products/').json()]

        self.assertEqual(names, ['Plain Block'])

    def test_certificates_are_read_in_one_query_for_the_whole_list(self):
        for number in range(3):
            make_product(name=f'Block {number}', certified_for_days=5)

        # products with their certificates, their packs, their stock
        with self.assertNumQueries(3):
            self.client.get('/api/products/')


class OrganicStockTests(TestCase):
    def test_stock_of_a_product_the_shop_hides_cannot_be_sold(self):
        product = make_product(name='Organic Block', certified_for_days=0)
        batch = Batch.objects.create(
            batch_code='T-1', manufactured_on=timezone.localdate(),
            expires_on=timezone.localdate() + timedelta(days=30),
        )
        row = InventoryItem.objects.create(
            variant=product.variants.get(), batch=batch, quantity=3,
        )
        self.assertTrue(InventoryItem.objects.sellable().exists())
        self.assertTrue(row.is_sellable)

        OrganicCertificate.objects.update(valid_until_on=timezone.localdate() - timedelta(days=1))

        self.assertFalse(InventoryItem.objects.sellable().exists())
        self.assertFalse(InventoryItem.objects.get().is_sellable)


class OrganicPublicationTests(TestCase):
    def test_a_product_that_says_organic_cannot_be_published_without_a_certificate(self):
        product = make_product(name='Organic Block')

        with self.assertRaisesMessage(ValidationError, NOT_CERTIFIED_MESSAGE):
            product.clean()

    def test_a_certified_one_can(self):
        make_product(name='Organic Block', certified_for_days=1).clean()
