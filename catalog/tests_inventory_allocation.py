"""Allocation-owned catalog availability tests for product-neutral lots."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APITestCase

from compliance.models import LabReport, LotOrigin

from .models import Batch, InventoryItem, Product, ProductVariant


class InventorySellabilityTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.product = Product.objects.create(name='Bellam', is_published=True)
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='VAJ-BLK-500',
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price=Decimal('180.00'),
            mrp=Decimal('210.00'),
        )
        self.batch = Batch.objects.create(
            batch_code='LOT-SELLABLE',
            manufactured_on=self.today - timedelta(days=2),
            expires_on=self.today + timedelta(days=30),
            pressed_kg=Decimal('20.00'),
            remaining_kg=Decimal('10.00'),
        )
        self.inventory = InventoryItem.objects.create(
            variant=self.variant,
            batch=self.batch,
            quantity=20,
        )

    def assert_allocation_is_sellable(self):
        allocation = (
            InventoryItem.objects
            .select_related('variant__product', 'batch')
            .get(pk=self.inventory.pk)
        )
        self.assertTrue(allocation.is_sellable)
        self.assertEqual(
            list(InventoryItem.objects.sellable().values_list('id', flat=True)),
            [self.inventory.id],
        )

    def test_lab_evidence_does_not_change_sellability(self):
        self.assert_allocation_is_sellable()

        report = LabReport.objects.create(
            batch=self.batch,
            lab_name='Envirocare',
            report_date=self.today,
            is_cleared=False,
        )
        self.assert_allocation_is_sellable()

        report.sulphur_detected = True
        report.save(update_fields=['sulphur_detected'])
        self.assert_allocation_is_sellable()

        report.sulphur_detected = False
        report.is_cleared = True
        report.save(update_fields=['sulphur_detected', 'is_cleared'])
        self.assert_allocation_is_sellable()

    def test_future_lot_is_not_sellable(self):
        self.batch.manufactured_on = self.today + timedelta(days=1)
        self.batch.save(update_fields=['manufactured_on'])
        self.assertFalse(self.inventory.is_sellable)
        self.assertFalse(InventoryItem.objects.sellable().exists())

    def test_each_sellability_condition_is_enforced(self):
        cases = (
            (self.product, 'is_published', False),
            (self.variant, 'is_active', False),
            (self.inventory, 'quantity', 0),
            (self.batch, 'status', Batch.Status.CLOSED),
            (self.batch, 'manufactured_on', self.today + timedelta(days=1)),
            (self.batch, 'expires_on', self.today - timedelta(days=1)),
        )

        for instance, field, invalid_value in cases:
            with self.subTest(field=field):
                original = getattr(instance, field)
                setattr(instance, field, invalid_value)
                instance.save(update_fields=[field])
                self.assertFalse(InventoryItem.objects.sellable().exists())
                setattr(instance, field, original)
                instance.save(update_fields=[field])


class PublicAllocationContractTests(APITestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.product = Product.objects.create(name='Published Bellam', is_published=True)
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='VAJ-BLK-500',
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price=Decimal('180.00'),
            mrp=Decimal('210.00'),
        )

    def test_published_product_without_inventory_remains_visible_as_out_of_stock(self):
        response = self.client.get('/api/products/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertFalse(response.data[0]['is_available'])
        self.assertFalse(response.data[0]['variants'][0]['is_available'])
        self.assertEqual(response.data[0]['variants'][0]['available_quantity'], 0)
        self.assertIsNone(response.data[0]['variants'][0]['current_lot'])
        self.assertIsNone(response.data[0]['current_lot'])

    def test_variant_and_product_current_lot_come_from_newest_sellable_allocation(self):
        older = self._cleared_allocation('LOT-OLD', manufactured_days_ago=10, quantity=7)
        newest = self._cleared_allocation('LOT-NEW', manufactured_days_ago=1, quantity=11)

        response = self.client.get(f'/api/products/{self.product.id}/')

        self.assertTrue(response.data['is_available'])
        variant = response.data['variants'][0]
        self.assertTrue(variant['is_available'])
        self.assertEqual(variant['available_quantity'], 18)
        self.assertEqual(variant['current_lot']['code'], newest.batch.batch_code)
        self.assertEqual(response.data['current_lot']['code'], newest.batch.batch_code)
        self.assertNotEqual(variant['current_lot']['code'], older.batch.batch_code)

    def test_newer_allocation_without_report_is_current_with_optional_proof(self):
        cleared = self._cleared_allocation('LOT-CLEARED', manufactured_days_ago=5, quantity=4)
        newer_batch = Batch.objects.create(
            batch_code='LOT-PENDING',
            manufactured_on=self.today - timedelta(days=1),
            expires_on=self.today + timedelta(days=30),
            pressed_kg=Decimal('10.00'),
        )
        InventoryItem.objects.create(
            variant=self.variant, batch=newer_batch, quantity=10,
        )

        response = self.client.get(f'/api/products/{self.product.id}/')

        self.assertEqual(response.data['variants'][0]['available_quantity'], 14)
        self.assertEqual(response.data['current_lot']['code'], newer_batch.batch_code)
        self.assertNotEqual(response.data['current_lot']['code'], cleared.batch.batch_code)
        self.assertIsNone(response.data['current_lot']['sulphur'])
        self.assertIsNone(response.data['current_lot']['moisture_pct'])
        self.assertEqual(response.data['current_lot']['lab'], '')

    def test_lot_weights_and_moisture_are_sent_as_text(self):
        allocation = self._cleared_allocation('LOT-TEXT', manufactured_days_ago=1, quantity=5)
        LabReport.objects.filter(batch=allocation.batch).update(moisture_pct=Decimal('4.0'))

        product = self.client.get('/api/products/').json()[0]

        for lot in (product['current_lot'], product['variants'][0]['current_lot']):
            self.assertEqual(lot['pressed_kg'], '20.00')
            self.assertEqual(lot['remaining_kg'], '10.00')
            self.assertEqual(lot['moisture_pct'], '4.0')
            self.assertEqual(lot['best_before'], str(self.today + timedelta(days=30)))

    def test_lot_without_a_report_sends_no_lab_facts(self):
        self._lot_on_sale()

        self.assert_current_lot_json()

    def test_lot_without_an_origin_sends_empty_text(self):
        self._lot_on_sale().origin.delete()

        self.assert_current_lot_json(mill='', farms='')

    def test_pending_report_is_not_published(self):
        batch = self._lot_on_sale()
        report = self._lab_report(batch, is_cleared=False)

        for sulphur_detected in (False, True):
            with self.subTest(sulphur_detected=sulphur_detected):
                report.sulphur_detected = sulphur_detected
                report.save(update_fields=['sulphur_detected'])

                self.assert_current_lot_json()

    def test_cleared_report_is_published(self):
        report = self._lab_report(self._lot_on_sale(), is_cleared=True)

        for sulphur_detected, label in ((False, 'Not detected'), (True, 'Detected')):
            with self.subTest(sulphur_detected=sulphur_detected):
                report.sulphur_detected = sulphur_detected
                report.save(update_fields=['sulphur_detected'])

                self.assert_current_lot_json(
                    sulphur=label,
                    moisture_pct='4.1',
                    lab='Envirocare',
                    best_before=(self.today + timedelta(days=90)).isoformat(),
                )

    def test_cleared_report_without_moisture_or_best_before_uses_the_lot_expiry(self):
        self._lab_report(
            self._lot_on_sale(), is_cleared=True, moisture_pct=None, best_before=None,
        )

        self.assert_current_lot_json(sulphur='Not detected', lab='Envirocare')

    def assert_current_lot_json(self, **facts):
        """Compare the JSON a client receives; response.data hides a Decimal sent as a number."""
        batch = Batch.objects.get()
        expected = {
            'id': batch.id,
            'code': 'LOT-ON-SALE',
            'pressed_on': self.today.isoformat(),
            'best_before': (self.today + timedelta(days=30)).isoformat(),
            'pressed_kg': '20.00',
            'remaining_kg': '10.50',
            'purity_note': 'No bleach',
            'sulphur': None,
            'moisture_pct': None,
            'lab': '',
            'mill': 'Anakapalli',
            'farms': 'Plot 12',
            **facts,
        }

        product = self.client.get('/api/products/').json()[0]

        self.assertEqual(product['current_lot'], expected)
        self.assertEqual(product['variants'][0]['current_lot'], expected)

    def _lot_on_sale(self):
        batch = Batch.objects.create(
            batch_code='LOT-ON-SALE',
            manufactured_on=self.today,
            expires_on=self.today + timedelta(days=30),
            purity_note='No bleach',
            pressed_kg=Decimal('20.00'),
            remaining_kg=Decimal('10.50'),
        )
        LotOrigin.objects.create(batch=batch, mill='Anakapalli', farms='Plot 12')
        InventoryItem.objects.create(variant=self.variant, batch=batch, quantity=10)
        return batch

    def _lab_report(self, batch, **fields):
        return LabReport.objects.create(**{
            'batch': batch,
            'lab_name': 'Envirocare',
            'report_date': self.today,
            'moisture_pct': Decimal('4.1'),
            'best_before': self.today + timedelta(days=90),
            **fields,
        })

    def _cleared_allocation(self, code, *, manufactured_days_ago, quantity):
        batch = Batch.objects.create(
            batch_code=code,
            manufactured_on=self.today - timedelta(days=manufactured_days_ago),
            expires_on=self.today + timedelta(days=30),
            pressed_kg=Decimal('20.00'),
            remaining_kg=Decimal('10.00'),
        )
        allocation = InventoryItem.objects.create(
            variant=self.variant,
            batch=batch,
            quantity=quantity,
        )
        LabReport.objects.create(
            batch=batch,
            lab_name='Envirocare',
            report_date=self.today,
            is_cleared=True,
        )
        return allocation
