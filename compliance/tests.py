"""Tests for allocation clearance and the Certificate of Origin."""

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from catalog.models import Batch, InventoryItem, Product, ProductVariant

from .models import LabReport, LotOrigin, ProductionStep


class AllocationClearanceTests(APITestCase):
    """Lab evidence is independent from publication and stock sellability."""

    def setUp(self):
        self.product = Product.objects.create(name='Jaggery Block')
        self.variant = ProductVariant.objects.create(
            product=self.product,
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price=Decimal('100.00'),
            mrp=Decimal('110.00'),
        )
        self.batch = Batch.objects.create(
            batch_code='AJ-114',
            manufactured_on=date(2026, 1, 12),
            # Relative to today: a fixed expiry date turns this lot unsellable
            # (and these tests red) once the calendar passes it.
            expires_on=timezone.localdate() + timedelta(days=270),
            pressed_kg=Decimal('10.00'),
        )
        self.inventory = InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=10,
        )

    def test_product_can_publish_without_cleared_report(self):
        self.product.is_published = True
        self.product.full_clean()
        self.product.save(update_fields=['is_published'])
        self.assertTrue(Product.objects.get(pk=self.product.pk).is_published)

    def test_uncleared_report_does_not_block_valid_allocation(self):
        LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare', report_date=date(2026, 1, 19),
            is_cleared=False,
        )
        self.product.is_published = True
        self.product.save(update_fields=['is_published'])
        self.assertTrue(InventoryItem.objects.sellable().exists())

    def test_cleared_report_preserves_valid_allocation_sellability(self):
        LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare', report_date=date(2026, 1, 19),
            is_cleared=True,
        )
        self.product.is_published = True
        self.product.save(update_fields=['is_published'])
        self.assertEqual(
            list(InventoryItem.objects.sellable().values_list('id', flat=True)),
            [self.inventory.id],
        )


class CertificateOfOriginTests(APITestCase):
    def setUp(self):
        self.batch = Batch.objects.create(
            batch_code='AJ-114',
            manufactured_on=date(2026, 1, 12), expires_on=date(2026, 10, 12),
        )

    def _url(self, code='AJ-114'):
        return f'/api/batches/{code}/certificate/'

    def test_certificate_for_cleared_lot_is_public(self):
        LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare Labs', report_date=date(2026, 1, 19),
            sulphur_detected=False, moisture_pct='4.1', best_before=date(2026, 10, 12),
            fssai_licence='10021003000456', is_cleared=True,
        )
        LotOrigin.objects.create(
            batch=self.batch, mill='Anakapalli, Andhra Pradesh',
            farms='Sattiraju · Bommu · Devi · Rao',
        )
        ProductionStep.objects.create(
            batch=self.batch, label='Nine-hour open-pan boil',
            detail='Nageshwara Rao, pan 2', happened_on=date(2026, 1, 12),
        )

        # No auth header — it's public.
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['lot'], 'AJ-114')
        self.assertEqual(response.data['sulphur'], 'Not detected')
        self.assertEqual(response.data['mill'], 'Anakapalli, Andhra Pradesh')
        self.assertEqual(response.data['fssai_licence'], '10021003000456')
        self.assertEqual(len(response.data['production_log']), 1)
        self.assertEqual(response.json()['moisture_pct'], '4.1')

    def test_certificate_without_a_moisture_reading_says_null(self):
        LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare', report_date=date(2026, 1, 19),
            is_cleared=True,
        )
        self.assertIsNone(self.client.get(self._url()).json()['moisture_pct'])

    def test_no_certificate_until_cleared(self):
        LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare', report_date=date(2026, 1, 19),
            is_cleared=False,
        )
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_unknown_lot_is_404(self):
        response = self.client.get(self._url('NOPE'))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
