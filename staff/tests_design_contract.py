"""Design-parity contract tests for the shared API and deterministic demo data."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from compliance.models import LabReport, LotOrigin, ProductionStep
from fulfilment.models import Shipment, TrackingEvent
from orders.models import Coupon, Order, OrderItem, WholesaleQuote
from payments.models import Payment


class StaffDesignContractTests(APITestCase):
    def setUp(self):
        User.objects.create_user(
            username='mill-lead', password='demo-pass', is_staff=True,
            first_name='Amrutha',
        )
        response = self.client.post('/api/staff/auth/login/', {
            'username': 'mill-lead', 'password': 'demo-pass',
        }, format='json')
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {response.data["token"]}')

        self.product = Product.objects.create(
            name='Anakapalli Bellam Block', subtitle='Fresh-pressed in wooden moulds',
            use_cases=['chai', 'payasam'], rating=Decimal('4.9'), review_count=84,
        )
        self.variant = ProductVariant.objects.create(
            product=self.product, sku='VAJ-SUG-BLK-500',
            form=ProductVariant.Form.BLOCK, pack_size_grams=500,
            price=Decimal('180'), mrp=Decimal('210'),
        )
        self.batch = Batch.objects.create(
            batch_code='AJ-114',
            manufactured_on=date(2026, 1, 12),
            # Relative to today: a fixed expiry date turns this lot unsellable
            # (and these tests red) once the calendar passes it.
            expires_on=timezone.localdate() + timedelta(days=270),
            pressed_kg=Decimal('1240'), remaining_kg=Decimal('310'),
        )
        InventoryItem.objects.create(variant=self.variant, batch=self.batch, quantity=620)
        LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare Labs', report_date=date(2026, 1, 13),
            sulphur_detected=False, moisture_pct=Decimal('4.1'), is_cleared=True,
        )
        LotOrigin.objects.create(
            batch=self.batch, mill='Anakapalli, Andhra Pradesh',
            farms='Sattiraju Cooperative · Plot 12',
        )
        ProductionStep.objects.create(
            batch=self.batch, label='Cane crushed', detail='Within four hours of cutting',
            happened_on=date(2026, 1, 12),
        )

    def test_public_product_exposes_proof_and_current_lot(self):
        self.product.is_published = True
        self.product.save(update_fields=['is_published'])
        response = self.client.get(f'/api/products/{self.product.id}/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['subtitle'], 'Fresh-pressed in wooden moulds')
        self.assertEqual(response.data['use_cases'], ['chai', 'payasam'])
        self.assertEqual(response.data['review_count'], 84)
        self.assertEqual(response.data['current_lot']['code'], 'AJ-114')
        self.assertEqual(Decimal(response.data['current_lot']['remaining_kg']), Decimal('310.00'))
        self.assertEqual(response.data['current_lot']['sulphur'], 'Not detected')

    def test_staff_dashboard_and_lot_record_are_live_read_models(self):
        customer = Customer.objects.create(phone='+919845022319', name='Ashok Rao')
        order = Order.objects.create(
            customer=customer, ship_name='Ashok Rao', ship_phone=customer.phone,
            ship_line='12 Mill Road', ship_city='Anakapalli', ship_pincode='531001',
            ship_state='Andhra Pradesh', subtotal=Decimal('900'), total=Decimal('810'),
            discount=Decimal('90'), status=Order.Status.PENDING,
        )
        OrderItem.objects.create(
            order=order, variant=self.variant, batch=self.batch, quantity=5,
            unit_price=Decimal('180'), line_total=Decimal('900'),
        )
        Payment.objects.create(
            order=order, provider=Payment.Provider.RAZORPAY,
            status=Payment.Status.PAID, amount=Decimal('810'),
        )

        dashboard = self.client.get('/api/staff/dashboard/')
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.data['orders_today']['total'], 1)
        self.assertEqual(Decimal(dashboard.data['revenue_today']), Decimal('810.00'))
        self.assertEqual(dashboard.data['open_lot']['code'], 'AJ-114')
        self.assertEqual(
            dashboard.data['open_lot']['product_names'],
            ['Anakapalli Bellam Block'],
        )
        self.assertEqual(dashboard.data['queue'][0]['customer_name'], 'Ashok Rao')

        lot = self.client.get(f'/api/staff/batches/{self.batch.id}/lot-record/')
        self.assertEqual(lot.status_code, 200)
        self.assertEqual(lot.data['lab']['sulphur_label'], 'Not detected')
        self.assertEqual(lot.data['origin']['mill'], 'Anakapalli, Andhra Pradesh')
        self.assertEqual(lot.data['production_log'][0]['label'], 'Cane crushed')
        self.assertEqual(lot.data['allocations'][0]['sku'], 'VAJ-SUG-BLK-500')
        self.assertEqual(lot.json()['pressed_kg'], '1240.00')
        self.assertEqual(lot.json()['remaining_kg'], '310.00')
        self.assertEqual(lot.json()['allocations'][0]['allocated_kg'], '310.000')

    def test_lot_record_of_a_bare_lot_has_no_proof(self):
        bare = Batch.objects.create(
            batch_code='AJ-BARE', manufactured_on=timezone.localdate(),
            expires_on=timezone.localdate() + timedelta(days=30),
        )

        response = self.client.get(f'/api/staff/batches/{bare.id}/lot-record/')

        self.assertEqual(response.status_code, 200)
        record = response.json()
        self.assertIsNone(record['lab'])
        self.assertIsNone(record['origin'])
        self.assertEqual((record['production_log'], record['allocations']), ([], []))
        self.assertEqual((record['pressed_kg'], record['percent_left']), ('0.00', 0))

    def test_dashboard_does_not_promote_expired_open_lot(self):
        Batch.objects.create(
            batch_code='AJ-EXPIRED',
            manufactured_on=date(2026, 8, 20),
            expires_on=date(2026, 8, 23),
            pressed_kg=Decimal('50'),
            remaining_kg=Decimal('50'),
            status=Batch.Status.OPEN,
        )

        response = self.client.get('/api/staff/dashboard/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['open_lot']['code'], 'AJ-114')

    def test_staff_can_manage_wholesale_quotes(self):
        created = self.client.post('/api/staff/wholesale-quotes/', {
            'business_name': 'Vizag Organics', 'contact_name': 'Maya',
            'phone': '+919900001122', 'email': 'maya@example.com',
            'quantity_kg': '50.00', 'product_form': 'BLOCK',
            'status': 'NEW', 'notes': 'Monthly supply',
        }, format='json')
        self.assertEqual(created.status_code, 201)
        quote_id = created.data['id']
        updated = self.client.patch(
            f'/api/staff/wholesale-quotes/{quote_id}/',
            {'status': 'QUOTED', 'quote_value': '14500.00'}, format='json',
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.data['status'], 'QUOTED')


class DemoSeedTests(APITestCase):
    def model_counts(self):
        return {
            model.__name__: model.objects.count()
            for model in (
                Product, ProductVariant, Batch, InventoryItem, Customer, Coupon,
                Order, OrderItem, Payment, Shipment, TrackingEvent, LabReport,
                LotOrigin, ProductionStep, WholesaleQuote, User,
            )
        }

    def test_seed_demo_is_complete_and_idempotent(self):
        call_command('seed_demo')
        first = self.model_counts()
        call_command('seed_demo')
        self.assertEqual(self.model_counts(), first)
        self.assertGreaterEqual(first['Product'], 6)
        self.assertGreaterEqual(first['Order'], 4)
        self.assertGreaterEqual(first['WholesaleQuote'], 2)
        self.assertTrue(Product.objects.filter(is_published=True).exists())
        self.assertTrue(Batch.objects.filter(batch_code='AJ-114', status='OPEN').exists())
        self.assertTrue(Order.objects.filter(code='VAJ-24119').exists())
        self.assertTrue(Shipment.objects.filter(awb='8829110234').exists())
        self.assertTrue(User.objects.filter(username='mill-lead', is_staff=True).exists())
