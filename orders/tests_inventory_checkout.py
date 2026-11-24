"""Checkout tests for allocation-level stock selection and decrement."""

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from compliance.models import LabReport
from orders.models import Order


class AllocationCheckoutTests(APITestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.customer = Customer.objects.create(phone='+919800000001', name='Buyer')
        token = AuthToken.objects.create(key='a' * 40, customer=self.customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        self.product = Product.objects.create(name='Checkout Bellam', is_published=True)
        self.variant = ProductVariant.objects.create(
            product=self.product,
            sku='VAJ-CHECK-500',
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=500,
            price=Decimal('180.00'),
            mrp=Decimal('210.00'),
        )
        self.batch = Batch.objects.create(
            batch_code='LOT-CHECK',
            manufactured_on=self.today,
            expires_on=self.today + timedelta(days=30),
            pressed_kg=Decimal('10.00'),
            remaining_kg=Decimal('10.00'),
        )
        self.inventory = InventoryItem.objects.create(
            variant=self.variant, batch=self.batch, quantity=10,
        )
    def payload(self, quantity):
        return {
            'items': [{'variant': self.variant.id, 'quantity': quantity}],
            'address': {
                'name': 'Buyer', 'phone': self.customer.phone,
                'line': 'Mill Road', 'city': 'Anakapalli',
                'pincode': '531001', 'state': 'Andhra Pradesh',
            },
        }

    def test_checkout_selects_allocation_lot_and_decrements_stock(self):
        response = self.client.post('/api/orders/', self.payload(3), format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['items'][0]['lot_code'], 'LOT-CHECK')
        self.inventory.refresh_from_db()
        self.assertEqual(self.inventory.quantity, 7)

    def test_lab_evidence_does_not_change_checkout_eligibility(self):
        missing = self.client.post('/api/orders/', self.payload(1), format='json')

        report = LabReport.objects.create(
            batch=self.batch,
            lab_name='Envirocare',
            report_date=self.today,
            is_cleared=False,
        )
        pending = self.client.post('/api/orders/', self.payload(1), format='json')

        report.sulphur_detected = True
        report.save(update_fields=['sulphur_detected'])
        sulphur_positive = self.client.post('/api/orders/', self.payload(1), format='json')

        report.sulphur_detected = False
        report.is_cleared = True
        report.save(update_fields=['sulphur_detected', 'is_cleared'])
        cleared = self.client.post('/api/orders/', self.payload(1), format='json')

        self.assertEqual(
            [response.status_code for response in (missing, pending, sulphur_positive, cleared)],
            [201, 201, 201, 201],
        )
        self.inventory.refresh_from_db()
        self.assertEqual(self.inventory.quantity, 6)

    def test_checkout_rejects_insufficient_stock_without_creating_order(self):
        response = self.client.post('/api/orders/', self.payload(11), format='json')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 0)
        self.inventory.refresh_from_db()
        self.assertEqual(self.inventory.quantity, 10)

    def test_checkout_drains_newest_allocation_then_uses_older_sellable_lot(self):
        older_batch = Batch.objects.create(
            batch_code='LOT-OLDER',
            manufactured_on=self.today - timedelta(days=5),
            expires_on=self.today + timedelta(days=20),
            pressed_kg=Decimal('10.00'),
            remaining_kg=Decimal('10.00'),
        )
        older_inventory = InventoryItem.objects.create(
            variant=self.variant, batch=older_batch, quantity=5,
        )
        LabReport.objects.create(
            batch=older_batch,
            lab_name='Envirocare',
            report_date=self.today,
            is_cleared=True,
        )

        response = self.client.post('/api/orders/', self.payload(12), format='json')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            [item['lot_code'] for item in response.data['items']],
            ['LOT-CHECK', 'LOT-OLDER'],
        )
        self.inventory.refresh_from_db()
        older_inventory.refresh_from_db()
        self.assertEqual(self.inventory.quantity, 0)
        self.assertEqual(older_inventory.quantity, 3)

    def test_checkout_fails_closed_for_each_invalid_allocation_state(self):
        cases = ('draft', 'inactive', 'zero', 'closed', 'future', 'expired')
        for case in cases:
            with self.subTest(case=case):
                self.product.is_published = case != 'draft'
                self.product.save(update_fields=['is_published'])
                self.variant.is_active = case != 'inactive'
                self.variant.save(update_fields=['is_active'])
                self.inventory.quantity = 0 if case == 'zero' else 10
                self.inventory.save(update_fields=['quantity'])
                self.batch.status = Batch.Status.CLOSED if case == 'closed' else Batch.Status.OPEN
                self.batch.manufactured_on = (
                    self.today + timedelta(days=1)
                    if case == 'future'
                    else self.today
                )
                self.batch.expires_on = (
                    self.today - timedelta(days=1)
                    if case == 'expired'
                    else self.today + timedelta(days=30)
                )
                self.batch.save(update_fields=['status', 'manufactured_on', 'expires_on'])

                response = self.client.post('/api/orders/', self.payload(1), format='json')

                self.assertEqual(response.status_code, 400)

        self.assertEqual(Order.objects.count(), 0)

    def test_failure_on_later_line_rolls_back_earlier_decrement(self):
        unavailable = ProductVariant.objects.create(
            product=self.product,
            sku='VAJ-NOSTOCK-250',
            form=ProductVariant.Form.BLOCK,
            pack_size_grams=250,
            price=Decimal('100.00'),
            mrp=Decimal('110.00'),
        )
        payload = self.payload(2)
        payload['items'].append({'variant': unavailable.id, 'quantity': 1})

        response = self.client.post('/api/orders/', payload, format='json')

        self.assertEqual(response.status_code, 400)
        self.inventory.refresh_from_db()
        self.assertEqual(self.inventory.quantity, 10)
        self.assertEqual(Order.objects.count(), 0)
