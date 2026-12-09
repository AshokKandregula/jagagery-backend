"""Tests for staff Batches & Inventory management."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from catalog.models import Batch, InventoryItem, Product, ProductVariant


class StaffStockTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')

        self.product = Product.objects.create(name='Sugarcane Jaggery')
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='AJ-BLK-500', pack_size_grams=500,
            price=Decimal('180'), mrp=Decimal('200'),
        )
        # Dates are built from today so the lot is in date whenever the suite
        # runs: a fixed expiry turns these tests red the day after it passes.
        self.today = timezone.localdate()
        self.batch = Batch.objects.create(
            batch_code='AJ-1',
            manufactured_on=self.today - timedelta(days=30),
            expires_on=self.today + timedelta(days=335),
            pressed_kg=Decimal('100.00'), remaining_kg=Decimal('100.00'),
        )

    # --- Batches ---------------------------------------------------------------
    def test_list_batches(self):
        res = self.client.get('/api/staff/batches/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data), 1)
        self.assertNotIn('product', res.data[0])

    def test_create_batch(self):
        res = self.client.post('/api/staff/batches/', {
            'batch_code': 'AJ-2',
            'manufactured_on': (self.today - timedelta(days=1)).isoformat(),
            'expires_on': (self.today + timedelta(days=364)).isoformat(),
            'purity_note': 'Nine-hour open-pan boil',
            'pressed_kg': '100.00', 'remaining_kg': '100.00',
        }, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertTrue(Batch.objects.filter(batch_code='AJ-2').exists())

    # --- Inventory -------------------------------------------------------------
    def test_create_and_list_inventory(self):
        res = self.client.post('/api/staff/inventory/', {
            'variant': self.variant.id, 'batch': self.batch.id, 'quantity': 120,
        }, format='json')
        self.assertEqual(res.status_code, 201)

        listing = self.client.get('/api/staff/inventory/')
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.data), 1)
        self.assertEqual(listing.data[0]['quantity'], 120)
        self.assertEqual(listing.data[0]['batch_code'], 'AJ-1')

    def test_adjust_inventory_quantity(self):
        item = InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=100,
        )
        res = self.client.patch(
            f'/api/staff/inventory/{item.id}/', {'quantity': 75}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        item.refresh_from_db()
        self.assertEqual(item.quantity, 75)

    def test_non_staff_forbidden(self):
        self.client.credentials()
        self.assertEqual(self.client.get('/api/staff/batches/').status_code, 401)
        self.assertEqual(self.client.get('/api/staff/inventory/').status_code, 401)
