"""An unpaid online order becomes cash on delivery; money that still arrives goes back."""

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from razorpay.errors import ServerError

from accounts.models import AuthToken, Customer
from orders.models import Order

from .models import Payment
from .testing import RazorpayTestCase


class SwitchToCashTests(RazorpayTestCase):
    def switch(self, order):
        return self.client.post(f'/api/orders/{order.id}/cash-on-delivery/')

    def payment_of(self, order):
        return self.client.get(f'/api/orders/{order.id}/payment/').json()

    def test_the_price_is_shown_first_and_then_owed_in_cash(self):
        order = self.place_order()
        self.start(order)
        self.assertEqual(self.payment_of(order)['cash_on_delivery_amount'], '452.00')
        switched = self.switch(order)
        self.assertEqual(switched.status_code, 200, switched.data)
        self.assertEqual(switched.json(), self.payment_of(order))
        self.assertEqual(
            {key: switched.json()[key] for key in (
                'payment_state', 'amount', 'handling_fee', 'cash_on_delivery_amount',
            )},
            {'payment_state': 'DUE_ON_DELIVERY', 'amount': '452.00', 'handling_fee': '25.00',
             'cash_on_delivery_amount': None},
        )
        order.refresh_from_db()
        self.assertEqual(
            (order.payment_method, order.payment_due_at, order.status), ('COD', None, 'PENDING'),
        )
        self.assertIsNone(self.start(order).json()['checkout'])

    def test_it_works_before_a_payment_was_ever_started(self):
        order = self.place_order()
        self.assertEqual(self.switch(order).json()['amount'], '452.00')
        self.assertEqual(Payment.objects.get().provider, 'COD')

    def test_switching_twice_takes_one_fee(self):
        order = self.place_order()
        self.switch(order)
        self.assertEqual(self.switch(order).json()['amount'], '452.00')
        self.assertEqual(Payment.objects.count(), 1)

    def test_a_late_payment_goes_back_and_never_pays_the_order(self):
        order = self.place_order()
        self.start(order)
        self.switch(order)
        self.deliver('order.paid', {'payment': self.razorpay.pay('order_1')})
        self.assertEqual([r['amount'] for r in self.razorpay.refunds.values()], [42700])
        self.assertEqual(self.payment_of(order)['payment_state'], 'DUE_ON_DELIVERY')
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING')

    def test_a_late_failed_try_changes_nothing_about_the_cash_payment(self):
        order = self.place_order()
        self.start(order)
        self.switch(order)
        failed = self.razorpay.pay('order_1', status='failed', captured=False)
        self.deliver('payment.failed', {'payment': failed})
        self.assertEqual(Payment.objects.get().status, 'PENDING')

    def test_an_order_paid_a_moment_ago_stays_paid(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1')
        refused = self.switch(order)
        self.assertEqual(refused.status_code, 400)
        self.assertIn('already paid', refused.json()['detail'])
        self.assertEqual(self.payment_of(order)['payment_state'], 'PAID')

    def test_money_a_bank_holds_keeps_the_order_online(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1', status='authorized', captured=False)
        self.assertEqual(self.switch(order).status_code, 400)
        self.assertIsNone(self.payment_of(order)['cash_on_delivery_amount'])

    def test_it_works_while_razorpay_does_not_answer(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.error = ServerError('down')
        self.assertEqual(self.switch(order).json()['amount'], '452.00')
        order.refresh_from_db()
        self.assertEqual(order.payment_method, 'COD')

    def test_a_payment_that_starts_during_the_switch_does_not_open_a_window(self):
        order = self.place_order()
        create = self.razorpay.order.create

        def switch_meanwhile(**options):
            reply = create(**options)
            self.assertEqual(self.switch(order).status_code, 200)
            return reply

        self.razorpay.order.create = switch_meanwhile
        refused = self.start(order)
        self.assertEqual(refused.status_code, 400)
        self.assertIn('cash on delivery', refused.json()['detail'])
        self.assertIsNone(Payment.objects.get().razorpay_order_id)

    def test_a_late_payment_found_without_a_webhook_goes_back_too(self):
        order = self.place_order()
        self.start(order)
        self.switch(order)
        self.razorpay.pay('order_1')
        for _ in range(2):
            call_command('reconcile_payments', stdout=StringIO())
            self.assertEqual([r['amount'] for r in self.razorpay.refunds.values()], [42700])
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment.status), ('PENDING', 'PENDING'))

    def test_an_order_past_its_time_cancelled_or_paid_cannot_be_switched(self):
        late = self.place_order()
        Order.objects.update(payment_due_at=timezone.now() - timedelta(minutes=1))
        cancelled = self.place_order()
        self.client.post(
            f'/api/orders/{cancelled.id}/cancellation/', {'reason': 'OTHER'}, format='json',
        )
        for order in (late, cancelled):
            self.assertIsNone(self.payment_of(order)['cash_on_delivery_amount'])
            refused = self.switch(order)
            self.assertEqual(refused.status_code, 400)
            self.assertIn('can no longer be changed', refused.json()['detail'])
            order.refresh_from_db()
            self.assertEqual(order.payment_method, 'UPI')

    def test_nobody_else_can_switch_it(self):
        order = self.place_order()
        other = Customer.objects.create(phone='+919000000002')
        AuthToken.objects.create(key='d' * 40, customer=other)
        self.sign_in('d' * 40)
        self.assertEqual(self.switch(order).status_code, 404)
        self.client.credentials()
        self.assertEqual(self.switch(order).status_code, 401)
        order.refresh_from_db()
        self.assertEqual(order.payment_method, 'UPI')


class PhoneForRazorpayTests(RazorpayTestCase):
    def contact(self):
        return self.start(self.place_order()).json()['checkout'].get('contact')

    def test_the_phone_number_stays_here_unless_the_setting_is_on(self):
        self.assertIsNone(self.contact())
        with override_settings(RAZORPAY_SEND_PHONE=True):
            self.assertEqual(self.contact(), '+919000000001')
