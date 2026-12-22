"""Starting, confirming and retrying an online payment, through the API."""

from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone
from razorpay.errors import BadRequestError, ServerError

from accounts.models import AuthToken, Customer
from orders.models import Coupon, Order

from .ledger import _attach_razorpay_order
from .models import Payment, PaymentAttempt
from .testing import KEY_ID, KEY_SECRET, RazorpayTestCase, sign


class StartOnlinePaymentTests(RazorpayTestCase):
    def test_razorpay_is_asked_for_exactly_the_order_total_in_paise(self):
        order = self.place_order()
        response = self.client.post(
            '/api/payments/', {'order': order.id, 'amount': '1.00'}, format='json',
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['checkout'], {
            'key_id': KEY_ID, 'razorpay_order_id': 'order_1',
            'amount_paise': 42700, 'currency': 'INR',
        })
        self.assertEqual(self.razorpay.orders['order_1']['amount'], 42700)
        self.assertEqual(self.razorpay.orders['order_1']['payment_capture'], 1)

    def test_paying_again_uses_the_same_razorpay_order(self):
        order = self.place_order()
        first = self.start(order)
        self.razorpay.pay('order_1', status='failed', error_code='BAD_REQUEST_ERROR')
        second = self.start(order)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.data['id'], first.data['id'])
        self.assertEqual(second.data['checkout'], first.data['checkout'])
        self.assertEqual(second.data['status'], 'PENDING')
        self.assertEqual(len(self.razorpay.orders), 1)

    def test_paying_again_finds_a_payment_whose_confirmation_was_lost(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1')
        response = self.start(order)
        self.assertEqual(response.data['status'], 'PAID')
        self.assertIsNone(response.data['checkout'])

    def test_a_paid_order_is_never_offered_for_payment_again(self):
        order = self.place_paid_order()
        response = self.start(order)
        self.assertEqual(response.data['status'], 'PAID')
        self.assertIsNone(response.data['checkout'])
        self.assertEqual(len(self.razorpay.orders), 1)

    def test_no_second_try_while_the_bank_holds_an_authorised_payment(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1', status='authorized', captured=False)
        response = self.start(order)
        self.assertEqual(response.data['status'], 'PENDING')
        self.assertIsNone(response.data['checkout'])
        # Not even past its time is the customer told to order again.
        Order.objects.update(payment_due_at=timezone.now() - timedelta(minutes=2))
        self.assertEqual(self.start(order).status_code, 200)

    def test_a_cancelled_order_cannot_be_paid(self):
        order = self.place_order()
        Order.objects.filter(pk=order.pk).update(
            status=Order.Status.CANCELLED, payment_due_at=None,
        )
        self.assertEqual(self.start(order).status_code, 400)
        self.assertFalse(Payment.objects.exists())

    def test_an_order_past_its_time_cannot_be_paid(self):
        order = self.place_order()
        Order.objects.filter(pk=order.pk).update(
            payment_due_at=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(self.start(order).status_code, 400)
        self.assertFalse(self.razorpay.orders)

    def test_closing_the_window_without_trying_leaves_the_same_payment_open(self):
        order = self.place_order()
        first = self.start(order)
        second = self.start(order)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(second.data['checkout'], first.data['checkout'])
        self.assertEqual(len(self.razorpay.orders), 1)

    def test_a_retry_is_refused_once_the_order_was_released(self):
        order = self.place_order()
        self.start(order)
        Order.objects.filter(pk=order.pk).update(
            status=Order.Status.CANCELLED, payment_due_at=None,
        )
        Payment.objects.update(status=Payment.Status.FAILED)
        response = self.start(order)
        self.assertEqual(response.status_code, 400)
        self.assertIn('no longer be paid', response.data['detail'])
        self.assertEqual(Payment.objects.get().status, Payment.Status.FAILED)

    def test_the_first_razorpay_order_is_kept_when_two_starts_race(self):
        order = self.place_order()
        _attach_razorpay_order(order, 'order_first')
        second = _attach_razorpay_order(order, 'order_second')
        self.assertEqual(second.razorpay_order_id, 'order_first')

    def test_the_customer_gets_45_minutes_to_start_paying(self):
        before = timezone.now()
        due_at = self.place_order().payment_due_at
        self.assertGreaterEqual(due_at, before + timedelta(minutes=45))
        self.assertLessEqual(due_at, timezone.now() + timedelta(minutes=45))

    def test_an_order_a_coupon_made_free_needs_no_razorpay(self):
        Coupon.objects.create(code='ALLFREE', percent_off=100)
        order = self.place_order(quantity=5, coupon='ALLFREE')
        self.assertEqual((order.total, order.payment_due_at), (Decimal('0.00'), None))
        with override_settings(RAZORPAY_KEY_ID=''):
            self.assertEqual(self.start(order).data['status'], 'PAID')
        self.assertFalse(self.razorpay.orders)

    def test_a_refused_check_never_tells_a_customer_who_may_have_paid_to_order_again(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1')
        self.razorpay.error = BadRequestError('Too many requests')
        response = self.start(order)
        self.assertEqual(response.status_code, 503)
        self.assertIn('Your order is safe', response.data['detail'])

    def test_a_payment_left_by_the_old_mock_can_be_paid_for_real(self):
        order = self.place_order()
        Payment.objects.create(
            order=order, provider=Payment.Provider.RAZORPAY, amount=order.total,
            provider_ref='mock_1234',
        )
        response = self.start(order)
        self.assertEqual(response.data['checkout']['razorpay_order_id'], 'order_1')
        self.razorpay.pay('order_1')
        self.assertEqual(self.confirm(response.data['id']).data['status'], 'PAID')

    def test_when_razorpay_cannot_be_reached_nothing_is_recorded_and_it_can_be_retried(self):
        order = self.place_order()
        for error, code in (
            (ServerError('down'), 503), (ConnectionError('down'), 503),
            (BadRequestError('bad key'), 400),
        ):
            self.razorpay.error = error
            self.assertEqual(self.start(order).status_code, code)
        self.assertFalse(Payment.objects.exists())
        self.razorpay.error = None
        self.assertEqual(self.start(order).status_code, 201)


class ConfirmOnlinePaymentTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_order()
        self.payment = Payment.objects.get(pk=self.start(self.order).data['id'])

    def assertNotPaid(self):
        self.payment.refresh_from_db()
        self.order.refresh_from_db()
        self.assertNotEqual(self.payment.status, Payment.Status.PAID)
        self.assertIsNone(self.payment.paid_at)
        self.assertIsNotNone(self.order.payment_due_at)

    def test_a_signed_captured_payment_pays_the_order(self):
        self.razorpay.pay('order_1')
        response = self.confirm(self.payment.id)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'PAID')
        self.assertEqual(response.data['provider_ref'], 'pay_1')
        self.assertIsNotNone(response.data['paid_at'])
        self.order.refresh_from_db()
        self.assertIsNone(self.order.payment_due_at)
        self.assertEqual(self.order.status, Order.Status.PENDING)

    def test_confirm_without_proof_is_refused(self):
        self.razorpay.pay('order_1')
        response = self.client.post(f'/api/payments/{self.payment.id}/confirm/', format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('razorpay_signature', response.data)
        self.assertNotPaid()

    def test_a_bad_signature_is_refused_and_nothing_is_recorded(self):
        self.razorpay.pay('order_1')
        response = self.confirm(self.payment.id, signature='0' * 64)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(PaymentAttempt.objects.exists())
        self.assertNotPaid()

    def test_a_signature_for_another_orders_payment_is_refused(self):
        response = self.confirm(self.payment.id, signature=sign(b'order_9|pay_1', KEY_SECRET))
        self.assertEqual(response.status_code, 400)
        self.assertNotPaid()

    def test_a_payment_razorpay_files_under_another_order_does_not_count(self):
        self.razorpay.pay('order_1', order_id='order_9')
        self.assertEqual(self.confirm(self.payment.id).status_code, 400)
        self.assertNotPaid()

    def test_a_wrong_amount_is_recorded_but_does_not_pay_the_order(self):
        self.razorpay.pay('order_1', amount=42699)
        self.assertEqual(self.confirm(self.payment.id).data['status'], 'PENDING')
        self.assertEqual(PaymentAttempt.objects.get().amount_paise, 42699)
        self.assertNotPaid()

    def test_a_wrong_currency_does_not_pay_the_order(self):
        self.razorpay.pay('order_1', currency='USD')
        self.assertEqual(self.confirm(self.payment.id).status_code, 200)
        self.assertNotPaid()

    def test_an_authorised_payment_waits_for_the_money(self):
        self.razorpay.pay('order_1', status='authorized', captured=False)
        self.assertEqual(self.confirm(self.payment.id).data['status'], 'PENDING')
        self.assertNotPaid()
        self.razorpay.pay('order_1')
        self.assertEqual(self.confirm(self.payment.id).data['status'], 'PAID')
        self.assertEqual(PaymentAttempt.objects.get().status, 'CAPTURED')

    def test_when_razorpay_cannot_be_asked_the_payment_stays_open(self):
        self.razorpay.pay('order_1')
        self.razorpay.error = ServerError('down')
        self.assertEqual(self.confirm(self.payment.id).status_code, 503)
        self.assertNotPaid()

    def test_confirming_twice_pays_once(self):
        self.razorpay.pay('order_1')
        first = self.confirm(self.payment.id)
        second = self.confirm(self.payment.id)
        self.assertEqual(second.data['paid_at'], first.data['paid_at'])
        self.assertEqual(PaymentAttempt.objects.count(), 1)

    def test_proof_of_a_second_payment_is_recorded_so_it_can_be_given_back(self):
        self.razorpay.pay('order_1')
        self.confirm(self.payment.id)
        self.razorpay.pay('order_1', 'pay_2')
        self.assertEqual(self.confirm(self.payment.id, 'pay_2').data['provider_ref'], 'pay_1')
        self.assertEqual(
            PaymentAttempt.objects.to_give_back().get().razorpay_payment_id, 'pay_2',
        )

    def test_someone_elses_payment_is_not_found(self):
        self.razorpay.pay('order_1')
        AuthToken.objects.create(
            key='x' * 40, customer=Customer.objects.create(phone='+919000000002'),
        )
        self.sign_in('x' * 40)
        self.assertEqual(self.confirm(self.payment.id).status_code, 404)
        self.assertEqual(self.start(self.order).status_code, 404)
        self.assertNotPaid()

    def test_signed_out_customers_cannot_confirm(self):
        self.client.credentials()
        self.assertEqual(self.confirm(self.payment.id).status_code, 401)

    def test_no_personal_data_is_kept(self):
        self.razorpay.pay('order_1')
        self.confirm(self.payment.id)
        attempt = PaymentAttempt.objects.get()
        self.assertEqual(attempt.upi_id_masked, 'l***@okbank')
        stored = ' '.join(str(value) for value in PaymentAttempt.objects.values().get().values())
        for secret in ('lakshmi', '9000000001', 'example.com'):
            self.assertNotIn(secret, stored)


class CashOnDeliveryTests(RazorpayTestCase):
    def test_cash_on_delivery_keeps_its_fee_and_never_calls_razorpay(self):
        order = self.place_order(method='COD')
        self.assertIsNone(order.payment_due_at)
        response = self.start(order)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['provider'], 'COD')
        self.assertEqual(Decimal(response.data['handling_fee']), Decimal('25.00'))
        self.assertEqual(Decimal(response.data['amount']), Decimal('452.00'))
        self.assertIsNone(response.data['checkout'])
        self.assertFalse(self.razorpay.orders)

    def test_a_customer_cannot_mark_cash_on_delivery_as_paid(self):
        payment_id = self.start(self.place_order(method='COD')).data['id']
        self.assertEqual(self.confirm(payment_id).status_code, 400)
        self.assertEqual(Payment.objects.get().status, Payment.Status.PENDING)


class NoKeysTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(override_settings(RAZORPAY_KEY_ID='', RAZORPAY_KEY_SECRET=''))

    def test_online_payment_says_it_is_not_available_and_records_nothing(self):
        order = self.place_order()
        response = self.start(order)
        self.assertEqual(response.status_code, 400)
        self.assertIn('not available', response.data['detail'])
        self.assertFalse(Payment.objects.exists())

    def test_a_customer_who_may_have_paid_is_not_told_to_order_again(self):
        order = self.place_order()
        with override_settings(RAZORPAY_KEY_ID='a', RAZORPAY_KEY_SECRET='b'):
            self.start(order)
        self.razorpay.error = BadRequestError('Authentication failed')
        self.assertEqual(self.start(order).status_code, 503)

    def test_cash_on_delivery_still_works(self):
        self.assertEqual(self.start(self.place_order(method='COD')).status_code, 201)

    def test_one_missing_key_is_as_good_as_none(self):
        for one in ({'RAZORPAY_KEY_ID': 'a'}, {'RAZORPAY_KEY_SECRET': 'b'}):
            with override_settings(**one):
                self.assertFalse(
                    self.client.get('/api/payments/options/').data['is_online_available'],
                )

    def test_the_options_say_whether_online_payment_is_available(self):
        self.client.credentials()
        self.assertEqual(
            self.client.get('/api/payments/options/').data, {'is_online_available': False},
        )
        with override_settings(RAZORPAY_KEY_ID='a', RAZORPAY_KEY_SECRET='b'):
            self.assertEqual(
                self.client.get('/api/payments/options/').data, {'is_online_available': True},
            )
