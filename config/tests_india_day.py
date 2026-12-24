"""The shop's day runs from midnight to midnight in India; the API still writes UTC times."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from rest_framework.test import APIClient, APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from fulfilment.models import Shipment, TrackingEvent
from orders.models import Order
from payments.testing import use_fake_razorpay
from staff.models import StaffToken

DAY = date(2026, 6, 15)
DAY_BEFORE = DAY - timedelta(days=1)
NEXT_DAY = DAY + timedelta(days=1)


def in_india(day, clock):
    """This wall-clock time in India, in UTC as `timezone.now()` gives it."""
    moment = datetime.combine(day, time.fromisoformat(clock), ZoneInfo('Asia/Kolkata'))
    return moment.astimezone(UTC)


def clock_at(day, clock):
    """Stop the server's clock at this time in India."""
    return patch('django.utils.timezone.now', return_value=in_india(day, clock))


class IndianDayTests(APITestCase):
    def setUp(self):
        customer = Customer.objects.create(phone='+919000000001')
        AuthToken.objects.create(key='c' * 40, customer=customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {"c" * 40}')

        StaffToken.objects.create(
            key='s' * 40, user=User.objects.create_user(username='mill', is_staff=True),
        )
        self.staff = APIClient()
        self.staff.credentials(HTTP_AUTHORIZATION=f'Token {"s" * 40}')

        self.product = Product.objects.create(name='Jaggery Block', is_published=True)
        self.variant = self.create_variant(500)
        batch = Batch.objects.create(
            batch_code='AJ-DAY', pressed_kg=Decimal('100'), remaining_kg=Decimal('100'),
            manufactured_on=DAY - timedelta(days=30), expires_on=DAY + timedelta(days=30),
        )
        self.stock = InventoryItem.objects.create(variant=self.variant, batch=batch, quantity=10)

    def create_variant(self, grams):
        return ProductVariant.objects.create(
            product=self.product, sku=f'VAJ-DAY-{grams}', form=ProductVariant.Form.BLOCK,
            pack_size_grams=grams, price=Decimal('180'), mrp=Decimal('220'),
        )

    def place_order(self, day, clock, method='COD'):
        with clock_at(day, clock):
            return self.client.post('/api/orders/', {
                'items': [{'variant': self.variant.id, 'quantity': 1}],
                'address': {
                    'name': 'Test Customer', 'phone': '+919000000001', 'line': '1 Test Street',
                    'city': 'Anakapalli', 'pincode': '531001', 'state': 'Andhra Pradesh',
                },
                'payment_method': method,
            }, format='json')

    def staff_get(self, path, day, clock):
        with clock_at(day, clock):
            return self.staff.get(f'/api/staff/{path}/').json()

    def orders_today(self, day, clock):
        return self.staff_get('dashboard', day, clock)['orders_today']['total']

    def assert_refused(self, response):
        self.assertEqual(response.status_code, 400)
        self.assertIn('does not have enough sellable stock', response.json()[0])

    def add_stock(self, day, clock, grams):
        with clock_at(day, clock):
            return self.staff.post('/api/staff/inventory/', {
                'variant': self.create_variant(grams).id, 'batch': self.stock.batch_id,
                'quantity': 1,
            }, format='json')

    def test_an_order_at_2_am_is_one_of_todays(self):
        self.place_order(DAY, '02:00')

        self.assertEqual(self.orders_today(DAY, '10:00'), 1)

    def test_an_order_at_11_59_pm_belongs_to_the_day_that_is_ending(self):
        self.place_order(DAY, '23:59')

        self.assertEqual(self.orders_today(DAY, '23:59'), 1)
        self.assertEqual(self.orders_today(NEXT_DAY, '00:01'), 0)

    def test_an_order_a_minute_after_midnight_belongs_to_the_next_day(self):
        self.place_order(DAY, '23:59')
        self.place_order(NEXT_DAY, '00:01')

        self.assertEqual(self.orders_today(NEXT_DAY, '00:02'), 1)

    def test_a_lot_is_sold_until_midnight_on_its_last_day(self):
        Batch.objects.update(expires_on=DAY)

        self.assertEqual(self.place_order(DAY, '23:59').status_code, 201)
        self.assert_refused(self.place_order(NEXT_DAY, '00:00'))
        self.assertEqual(Order.objects.count(), 1)
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, 9)

    def test_staff_see_a_lot_expire_at_midnight(self):
        Batch.objects.update(expires_on=DAY)

        for day, clock, is_expired in ((DAY, '23:59', False), (NEXT_DAY, '00:00', True)):
            with self.subTest(day=day, clock=clock):
                [batch] = self.staff_get('batches', day, clock)
                [stock] = self.staff_get('inventory', day, clock)
                open_lot = self.staff_get('dashboard', day, clock)['open_lot']
                self.assertEqual(batch['is_expired'], is_expired)
                self.assertEqual(stock['is_sellable'], not is_expired)
                self.assertEqual(open_lot is None, is_expired)

    def test_a_lot_is_sold_from_midnight_on_the_day_it_is_pressed(self):
        Batch.objects.update(manufactured_on=DAY)

        self.assert_refused(self.place_order(DAY_BEFORE, '23:59'))
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(self.place_order(DAY, '00:00').status_code, 201)

    def test_stock_is_added_to_a_lot_until_midnight_on_its_last_day(self):
        Batch.objects.update(expires_on=DAY)

        self.assertEqual(self.add_stock(DAY, '23:59', grams=250).status_code, 201)
        refused = self.add_stock(NEXT_DAY, '00:00', grams=1000)
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json(), {'batch': ['Select a lot that has not expired.']})
        self.assertEqual(InventoryItem.objects.count(), 2)

    def test_a_tracking_stop_typed_in_the_admin_is_india_time(self):
        order = self.place_order(DAY, '01:00').json()
        self.client.force_login(User.objects.create_superuser(username='owner'))

        self.client.post('/admin/fulfilment/shipment/add/', {
            'order': order['id'], 'courier': 'Delhivery', 'status': 'READY',
            'events-TOTAL_FORMS': 1, 'events-INITIAL_FORMS': 0, 'events-0-label': 'Packed',
            'events-0-happened_at_0': '2026-06-15', 'events-0-happened_at_1': '02:00',
        })

        stop = TrackingEvent.objects.get()
        self.assertEqual(stop.happened_at, in_india(DAY, '02:00'))
        self.assertEqual(str(stop), 'Packed @ 15 Jun 02:00')

    def test_the_api_writes_times_in_utc(self):
        use_fake_razorpay(self)

        placed = self.place_order(DAY, '23:50', method='UPI').json()
        shipment = Shipment.objects.create(order_id=placed['id'])
        TrackingEvent.objects.create(shipment=shipment, happened_at=in_india(DAY, '02:00'))
        read_back = self.client.get(f'/api/orders/{placed["id"]}/').json()
        tracking = self.client.get(f'/api/orders/{placed["id"]}/tracking/').json()

        for order in (placed, read_back):
            self.assertEqual(order['created_at'], '2026-06-15T18:20:00Z')
            self.assertEqual(order['payment_due_at'], '2026-06-15T19:05:00Z')
        self.assertEqual(tracking['placed_at'], '2026-06-15T18:20:00Z')
        self.assertEqual(tracking['shipment']['events'][0]['happened_at'], '2026-06-14T20:30:00Z')
