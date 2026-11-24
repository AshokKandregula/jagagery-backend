"""Automated tests for the catalog app.

Run them all with:   python manage.py test catalog

HOW TO READ THIS FILE
---------------------
- Each `class` groups related tests. We inherit from a Django test base class
  that gives us a fresh, empty TEST database for every test method.
- Each method whose name starts with `test_` is ONE test.
- `setUp()` runs automatically BEFORE each test method — we use it to create
  the sample rows a test needs, so every test starts from a known state.
- `self.assertEqual(a, b)` means "fail this test unless a == b".
  Other checks we use: assertTrue / assertFalse / assertIn / assertNotIn.
"""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Product, ProductVariant, Batch


# =============================================================================
# 1) MODEL TESTS — test the data layer directly (no HTTP involved).
#    TestCase = Django's base test class. It wraps each test in a database
#    transaction that is rolled back afterwards, so tests stay isolated.
# =============================================================================
class ProductModelTests(TestCase):
    def test_str_returns_name(self):
        """A Product prints as its name (used all over the admin & shell)."""
        product = Product.objects.create(name='Sugarcane Jaggery Block')
        # str(product) calls the model's __str__ method.
        self.assertEqual(str(product), 'Sugarcane Jaggery Block')

    def test_defaults(self):
        """A brand-new product is UNPUBLISHED and SUGARCANE by default."""
        product = Product.objects.create(name='Test Product')
        self.assertFalse(product.is_published)                       # default=False
        self.assertEqual(product.jaggery_type, Product.JaggeryType.SUGARCANE)


class BatchModelTests(TestCase):
    """PRD FR-8: expired batches must never be sold, so `is_expired` must be right."""

    def setUp(self):
        # Every test in this class needs a product to attach batches to.
        self.product = Product.objects.create(name='Sugarcane Jaggery Block')
        self.today = timezone.localdate()

    def test_batch_not_expired_when_expiry_in_future(self):
        batch = Batch.objects.create(
            batch_code='AJ-FUTURE',
            manufactured_on=self.today - timedelta(days=10),
            expires_on=self.today + timedelta(days=30),   # 30 days from now
        )
        self.assertFalse(batch.is_expired)

    def test_batch_expired_when_expiry_in_past(self):
        batch = Batch.objects.create(
            batch_code='AJ-PAST',
            manufactured_on=self.today - timedelta(days=400),
            expires_on=self.today - timedelta(days=1),     # yesterday
        )
        self.assertTrue(batch.is_expired)


# =============================================================================
# 2) API TESTS — test the real HTTP endpoints the frontends will call.
#    APITestCase (from DRF) gives us `self.client` to make fake GET/POST
#    requests and inspect the JSON response, without running a live server.
# =============================================================================
class ProductAPITests(APITestCase):
    def setUp(self):
        # One PUBLISHED product (should appear in the API) ...
        self.published = Product.objects.create(
            name='Published Block', is_published=True,
        )
        # ... and one UNPUBLISHED product (must be hidden — PRD FR-1).
        self.draft = Product.objects.create(
            name='Draft Powder', is_published=False,
        )
        # Give the published product a variant, to prove variants are nested.
        ProductVariant.objects.create(
            product=self.published,
            sku='VAJ-SUG-BLK-500',
            pack_size_grams=500,
            price='180.00',
            mrp='220.00',
        )
        self.list_url = '/api/products/'

    def test_list_returns_200(self):
        """The catalog list endpoint responds successfully."""
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_list_shows_only_published_products(self):
        """PRD FR-1: unpublished products must NOT leak into the public catalog."""
        response = self.client.get(self.list_url)
        names = [row['name'] for row in response.data]
        self.assertIn('Published Block', names)
        self.assertNotIn('Draft Powder', names)

    def test_list_nests_variants(self):
        """Each product carries its variants inline, so the storefront needs one call."""
        response = self.client.get(self.list_url)
        product_json = response.data[0]
        self.assertEqual(len(product_json['variants']), 1)
        self.assertEqual(product_json['variants'][0]['pack_size_grams'], 500)

    def test_variant_exposes_sku(self):
        """Listing cards show the confirmed-brand SKU code."""
        response = self.client.get(self.list_url)
        self.assertEqual(
            response.data[0]['variants'][0]['sku'], 'VAJ-SUG-BLK-500',
        )

    def test_detail_returns_the_product(self):
        """GET /api/products/{id}/ returns that single product."""
        response = self.client.get(f'/api/products/{self.published.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Published Block')


class ProductFilterAPITests(APITestCase):
    """Design 3a: the listing filters by form and by pack size."""

    def setUp(self):
        # A block product with a 500 g block variant ...
        self.block = Product.objects.create(name='Jaggery Block', is_published=True)
        ProductVariant.objects.create(
            product=self.block, sku='VAJ-SUG-BLK-500',
            form=ProductVariant.Form.BLOCK, pack_size_grams=500,
            price='180.00', mrp='220.00',
        )
        # ... and a powder product with a 1000 g powder variant.
        self.powder = Product.objects.create(name='Jaggery Powder', is_published=True)
        ProductVariant.objects.create(
            product=self.powder, sku='VAJ-SUG-PWD-1000',
            form=ProductVariant.Form.POWDER, pack_size_grams=1000,
            price='330.00', mrp='390.00',
        )

    def _names(self, response):
        return [row['name'] for row in response.data]

    def test_filter_by_form(self):
        """?form=BLOCK returns only products that have a BLOCK variant."""
        response = self.client.get('/api/products/?form=BLOCK')
        names = self._names(response)
        self.assertIn('Jaggery Block', names)
        self.assertNotIn('Jaggery Powder', names)

    def test_filter_by_form_is_case_insensitive(self):
        """?form=block works too (we upper-case it internally)."""
        response = self.client.get('/api/products/?form=block')
        self.assertIn('Jaggery Block', self._names(response))

    def test_filter_by_pack_size(self):
        """?pack_size=1000 returns only products with a 1 kg variant."""
        response = self.client.get('/api/products/?pack_size=1000')
        names = self._names(response)
        self.assertIn('Jaggery Powder', names)
        self.assertNotIn('Jaggery Block', names)

    def test_no_filter_returns_all_published(self):
        """With no query params, every published product is returned."""
        response = self.client.get('/api/products/')
        self.assertEqual(len(response.data), 2)
