"""Tests for the staff Products endpoints: see drafts + publish/unpublish.

Two things unique to the staff view (vs. the public catalog):
  1. It lists UNPUBLISHED products too (the public API hides them).
  2. Publishing validates catalog packs but is independent of lots and compliance.
"""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Product, ProductVariant


class StaffProductsTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')

        # A draft product that CAN be published: it has an active reusable pack.
        self.publishable = Product.objects.create(name='Sugarcane Jaggery', is_published=False)
        ProductVariant.objects.create(
            product=self.publishable,
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price='100.00',
            mrp='110.00',
        )
        # A draft product that CANNOT be published: it has no active pack.
        self.blocked = Product.objects.create(name='Palm Jaggery', is_published=False)

    def test_list_includes_unpublished_drafts(self):
        res = self.client.get('/api/staff/products/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data), 2)   # BOTH drafts — public API would show zero

    def test_publish_with_active_variant_succeeds(self):
        res = self.client.post(f'/api/staff/products/{self.publishable.id}/publish/')
        self.assertEqual(res.status_code, 200)
        self.publishable.refresh_from_db()
        self.assertTrue(self.publishable.is_published)

    def test_publish_without_active_variant_is_blocked(self):
        res = self.client.post(f'/api/staff/products/{self.blocked.id}/publish/')
        self.assertEqual(res.status_code, 400)
        self.blocked.refresh_from_db()
        self.assertFalse(self.blocked.is_published)   # stayed a draft

    def test_unpublish_takes_a_product_offline(self):
        self.publishable.is_published = True
        self.publishable.save(update_fields=['is_published'])
        res = self.client.post(f'/api/staff/products/{self.publishable.id}/unpublish/')
        self.assertEqual(res.status_code, 200)
        self.publishable.refresh_from_db()
        self.assertFalse(self.publishable.is_published)

    def test_non_staff_is_forbidden(self):
        self.client.credentials()   # drop the token
        res = self.client.get('/api/staff/products/')
        self.assertEqual(res.status_code, 401)

    def test_create_draft_with_multiple_variants(self):
        response = self.client.post('/api/staff/products/', {
            'name': 'Fresh Anakapalli Jaggery',
            'jaggery_type': Product.JaggeryType.SUGARCANE,
            'subtitle': 'Pressed this week',
            'description': 'Single-origin jaggery.',
            'is_published': True,
            'variants': [
                {
                    'sku': 'VAJ-SUG-BLK-500',
                    'form': ProductVariant.Form.BLOCK,
                    'pack_size_grams': 500,
                    'price': '180.00',
                    'mrp': '210.00',
                    'is_sample': False,
                },
                {
                    'sku': '   ',
                    'form': ProductVariant.Form.CUBES,
                    'pack_size_grams': 400,
                    'price': '120.00',
                    'mrp': '140.00',
                    'is_sample': True,
                },
            ],
        }, format='json')

        self.assertEqual(response.status_code, 201)
        product = Product.objects.get(name='Fresh Anakapalli Jaggery')
        self.assertFalse(product.is_published)
        self.assertEqual(product.variants.count(), 2)
        sample = product.variants.get(form=ProductVariant.Form.CUBES)
        self.assertIsNone(sample.sku)
        self.assertTrue(sample.is_sample)
        self.assertEqual(len(response.data['variants']), 2)

    def test_invalid_nested_variant_rolls_back_product_and_all_variants(self):
        before_products = Product.objects.count()
        before_variants = ProductVariant.objects.count()

        response = self.client.post('/api/staff/products/', {
            'name': 'Invalid Product',
            'jaggery_type': Product.JaggeryType.PALM,
            'variants': [
                {
                    'sku': 'VAJ-PAL-BLK-500', 'form': ProductVariant.Form.BLOCK,
                    'pack_size_grams': 500, 'price': '180.00', 'mrp': '210.00',
                },
                {
                    'sku': 'VAJ-PAL-CUB-400', 'form': ProductVariant.Form.CUBES,
                    'pack_size_grams': 400, 'price': '160.00', 'mrp': '150.00',
                },
            ],
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('variants', response.data)
        self.assertIn('mrp', response.data['variants'][1])
        self.assertEqual(Product.objects.count(), before_products)
        self.assertEqual(ProductVariant.objects.count(), before_variants)

    def test_create_rejects_non_positive_numbers_and_duplicate_sku(self):
        ProductVariant.objects.create(
            product=self.blocked, sku='VAJ-TAKEN', form=ProductVariant.Form.POWDER,
            pack_size_grams=500, price='100.00', mrp='110.00',
        )
        cases = [
            ({'pack_size_grams': 0}, 'pack_size_grams'),
            ({'price': '0.00'}, 'price'),
            ({'mrp': '0.00'}, 'mrp'),
            ({'sku': 'VAJ-TAKEN'}, 'sku'),
        ]
        base = {
            'sku': 'VAJ-UNIQUE', 'form': ProductVariant.Form.POWDER,
            'pack_size_grams': 500, 'price': '100.00', 'mrp': '110.00',
        }

        for overrides, field in cases:
            with self.subTest(field=field):
                response = self.client.post('/api/staff/products/', {
                    'name': f'Invalid {field}',
                    'jaggery_type': Product.JaggeryType.SUGARCANE,
                    'variants': [{**base, **overrides}],
                }, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.data['variants'][0])
                self.assertFalse(Product.objects.filter(name=f'Invalid {field}').exists())

    def test_create_rejects_duplicate_skus_inside_one_request(self):
        response = self.client.post('/api/staff/products/', {
            'name': 'Duplicate request',
            'jaggery_type': Product.JaggeryType.COCONUT,
            'variants': [
                {
                    'sku': ' VAJ-DUP ', 'form': ProductVariant.Form.BLOCK,
                    'pack_size_grams': 500, 'price': '100.00', 'mrp': '110.00',
                },
                {
                    'sku': 'VAJ-DUP', 'form': ProductVariant.Form.CUBES,
                    'pack_size_grams': 400, 'price': '120.00', 'mrp': '130.00',
                },
            ],
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('sku', response.data['variants'][1])
        self.assertFalse(Product.objects.filter(name='Duplicate request').exists())

    def test_create_rejects_whitespace_normalized_existing_sku(self):
        ProductVariant.objects.create(
            product=self.blocked, sku='VAJ-TRIM', form=ProductVariant.Form.POWDER,
            pack_size_grams=500, price='100.00', mrp='110.00',
        )

        response = self.client.post('/api/staff/products/', {
            'name': 'Trim conflict', 'jaggery_type': 'SUGARCANE',
            'variants': [{
                'sku': ' VAJ-TRIM ', 'form': 'BLOCK', 'pack_size_grams': 500,
                'price': '100.00', 'mrp': '110.00',
            }],
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('sku', response.data['variants'][0])
        self.assertFalse(Product.objects.filter(name='Trim conflict').exists())

    def test_create_rejects_more_than_one_hundred_variants(self):
        variants = [{
            'sku': f'VAJ-LIMIT-{index}', 'form': 'BLOCK',
            'pack_size_grams': 500, 'price': '100.00', 'mrp': '110.00',
        } for index in range(101)]

        response = self.client.post('/api/staff/products/', {
            'name': 'Too many variants', 'jaggery_type': 'SUGARCANE',
            'variants': variants,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('variants', response.data)
        self.assertFalse(Product.objects.filter(name='Too many variants').exists())

    def test_create_requires_a_name_type_and_at_least_one_variant(self):
        for payload in (
            {'jaggery_type': 'SUGARCANE', 'variants': [{}]},
            {'name': 'Missing type', 'variants': [{}]},
            {'name': 'No variants', 'jaggery_type': 'SUGARCANE', 'variants': []},
            {
                'name': 'Missing form', 'jaggery_type': 'SUGARCANE',
                'variants': [{
                    'pack_size_grams': 500, 'price': '100.00', 'mrp': '110.00',
                }],
            },
        ):
            with self.subTest(payload=payload):
                response = self.client.post('/api/staff/products/', payload, format='json')
                self.assertEqual(response.status_code, 400)

    def test_create_rejects_invalid_product_and_variant_choices(self):
        cases = [
            ('jaggery_type', 'MOLASSES', ProductVariant.Form.BLOCK),
            ('form', Product.JaggeryType.SUGARCANE, 'ROUND'),
        ]
        for field, jaggery_type, form in cases:
            with self.subTest(field=field):
                response = self.client.post('/api/staff/products/', {
                    'name': f'Invalid {field}', 'jaggery_type': jaggery_type,
                    'variants': [{
                        'form': form, 'pack_size_grams': 500,
                        'price': '100.00', 'mrp': '110.00',
                    }],
                }, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertFalse(Product.objects.filter(name=f'Invalid {field}').exists())

    def test_database_failure_during_second_variant_rolls_back_everything(self):
        real_create = ProductVariant.objects.create
        create_count = 0

        def fail_on_second_variant(**kwargs):
            nonlocal create_count
            create_count += 1
            if create_count == 2:
                raise IntegrityError('simulated database failure')
            return real_create(**kwargs)

        payload = {
            'name': 'Atomic product', 'jaggery_type': 'SUGARCANE',
            'variants': [
                {'form': 'BLOCK', 'pack_size_grams': 500, 'price': '100', 'mrp': '110'},
                {'form': 'CUBES', 'pack_size_grams': 400, 'price': '120', 'mrp': '130'},
            ],
        }
        with patch.object(ProductVariant.objects, 'create', side_effect=fail_on_second_variant):
            with self.assertRaises(IntegrityError):
                self.client.post('/api/staff/products/', payload, format='json')

        self.assertFalse(Product.objects.filter(name='Atomic product').exists())
        self.assertEqual(
            ProductVariant.objects.filter(product__name='Atomic product').count(), 0,
        )

    def test_customer_token_is_forbidden_from_creating_product(self):
        customer = Customer.objects.create(phone='+919900001234')
        token = AuthToken.objects.create(key='c' * 40, customer=customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        response = self.client.post('/api/staff/products/', {
            'name': 'Forbidden product', 'jaggery_type': 'SUGARCANE',
            'variants': [{
                'form': 'BLOCK', 'pack_size_grams': 500,
                'price': '100.00', 'mrp': '110.00',
            }],
        }, format='json')

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Product.objects.filter(name='Forbidden product').exists())

    def test_anonymous_user_cannot_create_product(self):
        self.client.credentials()

        response = self.client.post('/api/staff/products/', {
            'name': 'Anonymous product', 'jaggery_type': 'SUGARCANE',
            'variants': [{
                'form': 'BLOCK', 'pack_size_grams': 500,
                'price': '100.00', 'mrp': '110.00',
            }],
        }, format='json')

        self.assertEqual(response.status_code, 401)
        self.assertFalse(Product.objects.filter(name='Anonymous product').exists())

    def test_invalid_staff_token_cannot_create_product(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {"x" * 40}')

        response = self.client.post('/api/staff/products/', {
            'name': 'Invalid-token product', 'jaggery_type': 'SUGARCANE',
            'variants': [{
                'form': 'BLOCK', 'pack_size_grams': 500,
                'price': '100.00', 'mrp': '110.00',
            }],
        }, format='json')

        self.assertEqual(response.status_code, 401)
        self.assertFalse(Product.objects.filter(name='Invalid-token product').exists())

    def test_create_openapi_documents_success_and_error_responses(self):
        schema = SchemaGenerator().get_schema(request=None, public=True)
        operation = schema['paths']['/api/staff/products/']['post']

        self.assertEqual(
            set(operation['responses']), {'201', '400', '401', '403'},
        )
        self.assertEqual(
            operation['requestBody']['content']['application/json']['schema']['$ref'],
            '#/components/schemas/StaffProductCreate',
        )
        create_schema = schema['components']['schemas']['StaffProductCreate']
        self.assertIn(
            'Between 1 and 100',
            create_schema['properties']['variants']['description'],
        )
        self.assertEqual(
            operation['responses']['400']['content']['application/json']['schema']['$ref'],
            '#/components/schemas/StaffProductCreateError',
        )
        self.assertTrue(
            schema['components']['schemas']['Product']['properties']['current_lot']['nullable'],
        )

    def test_new_draft_is_hidden_then_can_publish_without_stock(self):
        response = self.client.post('/api/staff/products/', {
            'name': 'Hidden draft', 'jaggery_type': 'SUGARCANE',
            'variants': [{
                'form': 'BLOCK', 'pack_size_grams': 500,
                'price': '100.00', 'mrp': '110.00',
            }],
        }, format='json')
        self.assertEqual(response.status_code, 201)
        product_id = response.data['id']

        self.client.credentials()
        public = self.client.get('/api/products/')
        self.assertNotIn(product_id, [item['id'] for item in public.data])

        staff = User.objects.get(username='mill')
        login = self.client.post('/api/staff/auth/login/', {
            'username': staff.username, 'password': 'pw',
        }, format='json')
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {login.data["token"]}')
        publish = self.client.post(f'/api/staff/products/{product_id}/publish/')
        self.assertEqual(publish.status_code, 200)
        self.assertTrue(Product.objects.get(pk=product_id).is_published)

        self.client.credentials()
        public = self.client.get('/api/products/')
        published = next(item for item in public.data if item['id'] == product_id)
        self.assertFalse(published['is_available'])
