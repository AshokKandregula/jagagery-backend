"""Staff API tests for independent catalog, lots, and stock allocations."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone
from drf_spectacular.generators import SchemaGenerator
from rest_framework.test import APITestCase

from catalog.models import Batch, InventoryItem, Product, ProductVariant
from compliance.models import LabReport


class StaffInventoryAllocationTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        login = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'},
            format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {login.data["token"]}')
        self.today = timezone.localdate()
        self.product = Product.objects.create(name='Reusable Bellam')
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='VAJ-REUSE-500',
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price=Decimal('180.00'),
            mrp=Decimal('210.00'),
        )
        self.batch = Batch.objects.create(
            batch_code='LOT-1',
            manufactured_on=self.today - timedelta(days=1),
            expires_on=self.today + timedelta(days=30),
            pressed_kg=Decimal('10.00'),
            remaining_kg=Decimal('10.00'),
        )

    def test_product_can_publish_without_lot_inventory_or_lab(self):
        product = Product.objects.create(name='Catalog First')
        ProductVariant.objects.create(
            product=product,
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price=Decimal('100.00'),
            mrp=Decimal('110.00'),
        )

        response = self.client.post(f'/api/staff/products/{product.id}/publish/')

        self.assertEqual(response.status_code, 200)
        product.refresh_from_db()
        self.assertTrue(product.is_published)

    def test_product_without_active_variant_cannot_publish(self):
        product = Product.objects.create(name='No Active Pack')
        ProductVariant.objects.create(
            product=product,
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price=Decimal('100.00'),
            mrp=Decimal('110.00'),
            is_active=False,
        )

        response = self.client.post(f'/api/staff/products/{product.id}/publish/')

        self.assertEqual(response.status_code, 400)
        self.assertIn('active variant', response.data['detail'])

    def test_create_product_neutral_batch(self):
        response = self.client.post('/api/staff/batches/', {
            'batch_code': 'LOT-2',
            'manufactured_on': str(self.today),
            'expires_on': str(self.today + timedelta(days=90)),
            'pressed_kg': '25.00',
            'remaining_kg': '25.00',
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertNotIn('product', response.data)
        self.assertTrue(Batch.objects.filter(batch_code='LOT-2').exists())

    def test_batch_rejects_bad_dates_and_mass(self):
        bad_dates = self.client.post('/api/staff/batches/', {
            'batch_code': 'LOT-BAD',
            'manufactured_on': str(self.today),
            'expires_on': str(self.today - timedelta(days=1)),
            'pressed_kg': '2.00',
            'remaining_kg': '2.00',
        }, format='json')
        bad_mass = self.client.post('/api/staff/batches/', {
            'batch_code': 'LOT-NEGATIVE',
            'manufactured_on': str(self.today),
            'expires_on': str(self.today + timedelta(days=1)),
            'pressed_kg': '-1.00',
            'remaining_kg': '0.00',
        }, format='json')

        self.assertEqual(bad_dates.status_code, 400)
        self.assertIn('expires_on', bad_dates.data)
        self.assertEqual(bad_mass.status_code, 400)
        self.assertIn('pressed_kg', bad_mass.data)

    def test_create_inventory_allocation_returns_operational_labels(self):
        response = self.client.post('/api/staff/inventory/', {
            'variant': self.variant.id,
            'batch': self.batch.id,
            'quantity': 12,
        }, format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['product_name'], 'Reusable Bellam')
        self.assertEqual(response.data['sku'], 'VAJ-REUSE-500')
        self.assertEqual(response.data['pack_size_grams'], 500)
        self.assertEqual(Decimal(response.data['allocated_kg']), Decimal('6.00'))
        self.assertFalse(response.data['is_sellable'])

    def test_duplicate_allocation_is_rejected_with_adjust_instruction(self):
        InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=1,
        )

        response = self.client.post('/api/staff/inventory/', {
            'variant': self.variant.id,
            'batch': self.batch.id,
            'quantity': 2,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('adjust', str(response.data).lower())

    def test_allocation_cannot_exceed_batch_production_mass(self):
        response = self.client.post('/api/staff/inventory/', {
            'variant': self.variant.id,
            'batch': self.batch.id,
            'quantity': 21,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('quantity', response.data)
        self.assertFalse(InventoryItem.objects.exists())

    def test_allocation_mass_limit_counts_other_variants_in_same_lot(self):
        smaller = ProductVariant.objects.create(
            product=self.product,
            sku='VAJ-REUSE-400',
            form=ProductVariant.Form.CUBES,
            pack_size_grams=400,
            price=Decimal('150.00'),
            mrp=Decimal('170.00'),
        )
        InventoryItem.objects.create(variant=smaller, batch=self.batch, quantity=10)

        response = self.client.post('/api/staff/inventory/', {
            'variant': self.variant.id,
            'batch': self.batch.id,
            'quantity': 13,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('quantity', response.data)
        self.assertEqual(InventoryItem.objects.count(), 1)

    def test_allocation_rejects_inactive_variant_closed_or_expired_lot(self):
        cases = ('inactive', 'closed', 'expired')
        for case in cases:
            with self.subTest(case=case):
                self.variant.is_active = case != 'inactive'
                self.variant.save(update_fields=['is_active'])
                self.batch.status = Batch.Status.CLOSED if case == 'closed' else Batch.Status.OPEN
                self.batch.expires_on = (
                    self.today - timedelta(days=1)
                    if case == 'expired'
                    else self.today + timedelta(days=30)
                )
                self.batch.save(update_fields=['status', 'expires_on'])

                response = self.client.post('/api/staff/inventory/', {
                    'variant': self.variant.id,
                    'batch': self.batch.id,
                    'quantity': 1,
                }, format='json')

                self.assertEqual(response.status_code, 400)
                self.assertFalse(InventoryItem.objects.exists())

    def test_legacy_invalid_allocation_can_be_reduced_but_not_increased(self):
        allocation = InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=20,
        )
        self.batch.pressed_kg = Decimal('1.00')
        self.batch.status = Batch.Status.CLOSED
        self.batch.expires_on = self.today - timedelta(days=1)
        self.batch.save(update_fields=['pressed_kg', 'status', 'expires_on'])
        self.variant.is_active = False
        self.variant.save(update_fields=['is_active'])

        reduced = self.client.patch(
            f'/api/staff/inventory/{allocation.id}/',
            {'quantity': 10},
            format='json',
        )
        increased = self.client.patch(
            f'/api/staff/inventory/{allocation.id}/',
            {'quantity': 11},
            format='json',
        )

        self.assertEqual(reduced.status_code, 200)
        self.assertEqual(reduced.data['quantity'], 10)
        self.assertEqual(increased.status_code, 400)
        self.assertEqual(set(increased.data), {'variant', 'batch', 'quantity'})
        allocation.refresh_from_db()
        self.assertEqual(allocation.quantity, 10)

    def test_stock_in_a_lot_with_a_lab_report_can_move_to_another_lot(self):
        LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare', report_date=self.today,
        )
        other = self._create_lot('LOT-2', pressed_kg='3.00')
        allocation = InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=20,
        )

        response = self.client.patch(
            f'/api/staff/inventory/{allocation.id}/',
            {'batch': other.id, 'quantity': 6},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['batch_code'], 'LOT-2')
        allocation.refresh_from_db()
        self.assertEqual((allocation.batch_id, allocation.quantity), (other.id, 6))

    def test_refused_move_to_another_lot_changes_nothing(self):
        small = self._create_lot('LOT-SMALL', pressed_kg='1.00')
        taken = self._create_lot('LOT-TAKEN', pressed_kg='10.00')
        InventoryItem.objects.create(variant=self.variant, batch=taken, quantity=1)
        allocation = InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=4,
        )
        cases = (
            ('too small', small.id, 'quantity'),
            ('already holds this pack', taken.id, 'non_field_errors'),
            ('not a lot', 'abc', 'batch'),
        )
        for case, batch, error_field in cases:
            with self.subTest(case=case):
                response = self.client.patch(
                    f'/api/staff/inventory/{allocation.id}/',
                    {'batch': batch},
                    format='json',
                )

                self.assertEqual(response.status_code, 400)
                self.assertEqual(list(response.data), [error_field])
                allocation.refresh_from_db()
                self.assertEqual(
                    (allocation.batch_id, allocation.quantity), (self.batch.id, 4),
                )

    def _create_lot(self, batch_code, pressed_kg):
        return Batch.objects.create(
            batch_code=batch_code,
            manufactured_on=self.today - timedelta(days=1),
            expires_on=self.today + timedelta(days=30),
            pressed_kg=Decimal(pressed_kg),
            remaining_kg=Decimal(pressed_kg),
        )

    def test_sulphur_positive_report_cannot_clear_stock(self):
        response = self.client.post('/api/staff/lab-reports/', {
            'batch': self.batch.id,
            'lab_name': 'Envirocare',
            'report_date': str(self.today),
            'sulphur_detected': True,
            'is_cleared': True,
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('is_cleared', response.data)
        self.assertFalse(LabReport.objects.exists())

    def test_lab_report_state_does_not_change_allocation_sellability(self):
        self.product.is_published = True
        self.product.save(update_fields=['is_published'])
        allocation = InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=1,
        )

        without_report = self.client.get('/api/staff/inventory/').data[0]
        report = LabReport.objects.create(
            batch=self.batch,
            lab_name='Envirocare',
            report_date=self.today,
            is_cleared=False,
        )
        pending = self.client.get(f'/api/staff/inventory/{allocation.id}/').data
        report.sulphur_detected = True
        report.save(update_fields=['sulphur_detected'])
        sulphur_positive = self.client.get(
            f'/api/staff/inventory/{allocation.id}/',
        ).data
        report.sulphur_detected = False
        report.is_cleared = True
        report.save(update_fields=['sulphur_detected', 'is_cleared'])
        cleared = self.client.get(f'/api/staff/inventory/{allocation.id}/').data

        self.assertTrue(without_report['is_sellable'])
        self.assertTrue(pending['is_sellable'])
        self.assertTrue(sulphur_positive['is_sellable'])
        self.assertTrue(cleared['is_sellable'])
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_published)

    def test_openapi_exposes_neutral_batches_and_variant_availability(self):
        schema = SchemaGenerator().get_schema(request=None, public=True)

        batch_fields = schema['components']['schemas']['StaffBatch']['properties']
        variant_fields = schema['components']['schemas']['ProductVariant']['properties']
        self.assertNotIn('product', batch_fields)
        self.assertNotIn('product_name', batch_fields)
        self.assertIn('is_available', variant_fields)
        self.assertIn('available_quantity', variant_fields)
        self.assertIn('current_lot', variant_fields)
        current_lot_fields = schema['components']['schemas']['CurrentLot']['properties']
        self.assertIn('code', current_lot_fields)
        self.assertIn('best_before', current_lot_fields)
        self.assertIn('sulphur', current_lot_fields)
        self.assertIn('farms', current_lot_fields)
        lot_record_fields = schema['components']['schemas']['StaffLotRecord']['properties']
        self.assertIn('allocations', lot_record_fields)
        self.assertIn('production_log', lot_record_fields)
        dashboard_fields = schema['components']['schemas']['StaffDashboard']['properties']
        self.assertIn('open_lot', dashboard_fields)
        self.assertIn('alerts', dashboard_fields)
        lab_description = schema['paths']['/api/staff/lab-reports/']['get']['description']
        self.assertIn('Optional lab evidence', lab_description)
        self.assertIn('not sales', lab_description)
