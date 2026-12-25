"""A customer's past orders: only their own, in pages, with what each one really cost."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from accounts.models import AuthToken, Customer
from catalog.models import Batch, InventoryItem, ProductVariant
from orders.models import Coupon, Order

from .models import Payment, PaymentAttempt, PaymentRefund
from .testing import RazorpayTestCase

HISTORY = '/api/order-history/'


class OrderHistoryTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        self.stock.quantity = 100
        self.stock.save(update_fields=['quantity'])

    def history(self, before=''):
        response = self.client.get(HISTORY, {'before': before} if before else {})
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_a_row_says_what_was_bought_and_what_it_cost(self):
        order = self.place_paid_order()
        [row] = self.history()['results']
        self.assertEqual(
            {key: row[key] for key in (
                'id', 'code', 'status', 'status_display', 'payment_method', 'payment_due_at',
                'payment_state', 'payment_state_display', 'amount',
            )},
            {
                'id': order.id, 'code': order.code, 'status': 'PENDING',
                'status_display': 'To pack', 'payment_method': 'UPI', 'payment_due_at': None,
                'payment_state': 'PAID', 'payment_state_display': 'Paid', 'amount': '427.00',
            },
        )
        self.assertEqual([dict(product) for product in row['products']], [{
            'name': 'Jaggery Block', 'form': 'BLOCK', 'form_display': 'Block',
            'pack_size_grams': 500, 'quantity': 2,
        }])

    def test_a_product_packed_from_two_lots_is_one_product_in_the_row(self):
        today = timezone.localdate()
        older = Batch.objects.create(
            batch_code='AJ-OLD', manufactured_on=today - timedelta(days=5),
            expires_on=today + timedelta(days=80),
        )
        InventoryItem.objects.create(variant=self.variant, batch=older, quantity=5)
        self.stock.quantity = 1
        self.stock.save(update_fields=['quantity'])
        order = self.place_order(quantity=3)
        self.assertEqual(order.items.count(), 2)
        [row] = self.history()['results']
        self.assertEqual([product['quantity'] for product in row['products']], [3])

    def test_two_pack_sizes_of_one_product_stay_apart(self):
        kilo = ProductVariant.objects.create(
            product=self.variant.product, form=ProductVariant.Form.BLOCK, pack_size_grams=1000,
            price=Decimal('340.00'), mrp=Decimal('400.00'),
        )
        InventoryItem.objects.create(variant=kilo, batch=self.stock.batch, quantity=5)
        self.client.post('/api/orders/', {
            'items': [{'variant': self.variant.id, 'quantity': 2}, {'variant': kilo.id, 'quantity': 1}],
            'address': {
                'name': 'Test Customer', 'phone': '+919000000001', 'line': '1 Test Street',
                'city': 'Anakapalli', 'pincode': '531001', 'state': 'Andhra Pradesh',
            },
            'payment_method': 'COD',
        }, format='json')
        [row] = self.history()['results']
        self.assertEqual(
            [(product['pack_size_grams'], product['quantity']) for product in row['products']],
            [(500, 2), (1000, 1)],
        )

    def test_an_unpaid_online_order_can_be_told_apart(self):
        self.place_order()
        [row] = self.history()['results']
        self.assertEqual(row['payment_state'], 'AWAITING_PAYMENT')
        self.assertIsNotNone(row['payment_due_at'])
        self.assertEqual(row['amount'], '427.00')

    def test_money_a_bank_holds_is_being_checked_not_asked_for_again(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1', status='authorized', captured=False)
        self.start(order)
        self.assertEqual(self.history()['results'][0]['payment_state'], 'CHECKING_PAYMENT')

    def test_money_that_does_not_match_is_being_checked_until_it_was_sent_back(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1', amount=100)
        self.start(order)
        self.assertEqual(self.history()['results'][0]['payment_state'], 'CHECKING_PAYMENT')
        refund = PaymentRefund.objects.create(
            attempt=order.payment.attempts.get(), idempotency_key='all-of-it-1',
            status='REQUESTED', amount_paise=100,
        )
        self.assertEqual(self.history()['results'][0]['payment_state'], 'CHECKING_PAYMENT')
        refund.status = 'PROCESSED'
        refund.save(update_fields=['status'])
        self.assertEqual(self.history()['results'][0]['payment_state'], 'AWAITING_PAYMENT')

    def test_an_order_past_its_time_to_pay_says_so(self):
        order = self.place_order()
        Order.objects.filter(pk=order.pk).update(
            payment_due_at=timezone.now() - timedelta(minutes=1),
        )
        self.assertEqual(self.history()['results'][0]['payment_state'], 'PAYMENT_EXPIRED')

    def test_cash_on_delivery_costs_the_fee_too_even_before_the_payment_is_started(self):
        order = self.place_order(method='COD')
        self.assertEqual(self.history()['results'][0]['amount'], '452.00')
        started = self.start(order).data
        self.assertEqual(self.history()['results'][0]['amount'], started['amount'])
        self.assertEqual(started['amount'], '452.00')

    def test_older_orders_follow_without_a_gap_or_a_double_while_a_new_one_arrives(self):
        placed = [self.place_order(method='COD', quantity=1).id for _ in range(12)]
        first = self.history()
        self.assertEqual([row['id'] for row in first['results']], placed[:1:-1])
        self.place_order(method='COD', quantity=1)
        second = self.history(before=first['next_before'])
        self.assertEqual([row['id'] for row in second['results']], [placed[1], placed[0]])
        self.assertIsNone(second['next_before'])

    def test_a_last_page_that_is_exactly_full_offers_no_next_one(self):
        for _ in range(10):
            self.place_order(method='COD', quantity=1)
        page = self.history()
        self.assertEqual((len(page['results']), page['next_before']), (10, None))

    def test_a_damaged_page_marker_shows_the_newest_orders(self):
        order = self.place_order()
        for marker in ('abc', '-1', '9' * 40, '9' * 5000, '²'):
            self.assertEqual([row['id'] for row in self.history(before=marker)['results']], [order.id])

    def test_no_orders_is_an_empty_page(self):
        self.assertEqual(self.history(), {'results': [], 'next_before': None})

    def test_the_number_of_queries_does_not_grow_with_the_list(self):
        def place_with_an_attempt(number):
            order = self.place_order(quantity=1)
            self.start(order)
            PaymentAttempt.objects.create(
                payment=order.payment, razorpay_payment_id=f'pay_{number}', amount_paise=100,
                currency='INR', status='CAPTURED',
            )

        place_with_an_attempt(0)
        with self.assertNumQueries(7):
            self.history()
        for number in range(1, 5):
            place_with_an_attempt(number)
        with self.assertNumQueries(7):
            self.history()


class OnlyTheirOwnOrdersTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_paid_order()

    def test_another_customer_finds_none_of_it(self):
        other = Customer.objects.create(phone='+919000000002')
        AuthToken.objects.create(key='d' * 40, customer=other)
        self.sign_in('d' * 40)
        self.assertEqual(self.client.get(HISTORY).data['results'], [])
        for path in ('', 'payment/', 'tracking/'):
            response = self.client.get(f'/api/orders/{self.order.id}/{path}')
            self.assertEqual(response.status_code, 404, path)

    def test_signed_out_is_refused(self):
        self.client.credentials()
        for path in (HISTORY, f'/api/orders/{self.order.id}/payment/'):
            self.assertEqual(self.client.get(path).status_code, 401, path)


class OrderPaymentTests(RazorpayTestCase):
    def payment_of(self, order):
        response = self.client.get(f'/api/orders/{order.id}/payment/')
        self.assertEqual(response.status_code, 200)
        return response.data

    def test_a_paid_order_shows_when_and_with_which_reference(self):
        order = self.place_paid_order()
        paid = self.payment_of(order)
        self.assertEqual(
            (paid['payment_state'], paid['payment_state_display'], paid['amount'], paid['handling_fee'],
             paid['reference'], paid['refunds']),
            ('PAID', 'Paid', '427.00', '0.00', 'pay_1', []),
        )
        self.assertIsNotNone(paid['paid_at'])

    def test_cash_on_delivery_shows_its_fee_before_and_after_delivery(self):
        order = self.place_order(method='COD')
        self.start(order)
        due = self.payment_of(order)
        self.assertEqual(
            (due['payment_state'], due['handling_fee'], due['amount'], due['paid_at'], due['reference']),
            ('DUE_ON_DELIVERY', '25.00', '452.00', None, ''),
        )
        Order.objects.filter(pk=order.pk).update(status='DELIVERED')
        self.assertEqual(self.payment_of(order)['payment_state'], 'PAID_ON_DELIVERY')

    def test_a_later_change_of_the_fee_never_rewrites_what_was_charged(self):
        order = self.place_order(method='COD')
        self.start(order)
        with patch('payments.models.COD_HANDLING_FEE', Decimal('40.00')):
            charged = self.payment_of(order)
            [row] = self.client.get(HISTORY).data['results']
        self.assertEqual((charged['handling_fee'], charged['amount']), ('25.00', '452.00'))
        self.assertEqual(row['amount'], '452.00')

    def test_an_order_whose_payment_never_started_shows_what_starting_it_would_ask(self):
        cash = self.payment_of(self.place_order(method='COD'))
        self.assertEqual((cash['handling_fee'], cash['amount']), ('25.00', '452.00'))
        online = self.payment_of(self.place_order())
        self.assertEqual(
            (online['payment_state'], online['handling_fee'], online['amount']),
            ('AWAITING_PAYMENT', '0.00', '427.00'),
        )

    def test_an_order_a_coupon_made_free_is_paid(self):
        Coupon.objects.create(code='ALLFREE', percent_off=100)
        order = self.place_order(quantity=5, coupon='ALLFREE')
        self.assertEqual(order.total, Decimal('0.00'))
        free = self.payment_of(order)
        self.assertEqual((free['payment_state'], free['amount']), ('PAID', '0.00'))

    def test_only_refunds_razorpay_took_on_are_shown(self):
        order = self.place_paid_order()
        attempt = order.payment.attempts.get()
        for key, status, paise in (
            ('sent-back-1', 'PROCESSED', 10000), ('on-its-way-1', 'PENDING', 5000),
            ('reserved-01', 'REQUESTED', 2000), ('failed-0001', 'FAILED', 3000),
        ):
            PaymentRefund.objects.create(
                attempt=attempt, idempotency_key=key, status=status, amount_paise=paise,
                reason='A note for staff only',
            )
        other = Payment.objects.create(
            order=self.place_order(), provider='RAZORPAY', amount=Decimal('427.00'),
        )
        PaymentRefund.objects.create(
            attempt=PaymentAttempt.objects.create(
                payment=other, razorpay_payment_id='pay_other', amount_paise=42700,
                currency='INR', status='CAPTURED',
            ),
            idempotency_key='another-order', status='PROCESSED', amount_paise=900,
        )
        shown = self.payment_of(order)
        self.assertEqual(shown['payment_state'], 'PAID')
        self.assertEqual(
            [(refund['amount'], refund['status'], refund['status_display'])
             for refund in shown['refunds']],
            [('100.00', 'SENT_BACK', 'Sent back'), ('50.00', 'ON_ITS_WAY', 'On its way')],
        )
        self.assertNotIn('A note for staff only', str(shown))
