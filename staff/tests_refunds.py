"""Staff refunds: never more than was paid, never twice for one request."""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.utils import timezone
from razorpay.errors import BadRequestError, ServerError

from orders.models import Order
from payments.models import PaymentRefund
from payments.testing import RazorpayTestCase


class StaffRefundTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        get_user_model().objects.create_user(username='mill', password='pw', is_staff=True)
        self.order = self.place_paid_order()
        self.client.credentials()
        login = self.client.post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.staff_token = login.data['token']
        self.sign_in(self.staff_token)

    def refund(self, key='refund-key-1', **body):
        return self.client.post(
            f'/api/staff/orders/{self.order.id}/refund/',
            {'request_key': key, **body}, format='json',
        )

    def test_part_and_then_the_rest_can_be_refunded_and_nothing_more(self):
        first = self.refund('refund-key-1', amount='100.00', reason='Broken pack')
        self.assertEqual(first.status_code, 201)
        self.assertEqual((first.data['amount'], first.data['status']), ('100.00', 'PENDING'))
        too_much = self.refund('refund-key-2', amount='327.01')
        self.assertEqual(too_much.status_code, 400)
        self.assertIn('327.00', too_much.data['detail'])
        self.assertEqual(self.refund('refund-key-3').data['amount'], '327.00')
        self.assertEqual(self.refund('refund-key-4').status_code, 400)
        self.assertEqual(PaymentRefund.objects.count(), 2)
        self.assertEqual([r['amount'] for r in self.razorpay.refunds.values()], [10000, 32700])

    def test_the_same_key_never_refunds_twice(self):
        first = self.refund(amount='100.00')
        again = self.refund(amount='100.00')
        self.assertEqual((again.status_code, again.data['id']), (200, first.data['id']))
        self.assertEqual(len(self.razorpay.refunds), 1)

    def test_a_key_cannot_be_reused_for_another_amount(self):
        self.refund(amount='100.00')
        self.assertEqual(self.refund(amount='200.00').status_code, 400)

    def test_no_answer_keeps_the_amount_reserved_and_the_same_key_finishes_it(self):
        self.razorpay.error = ServerError('timeout')
        self.assertEqual(self.refund().status_code, 503)
        self.assertEqual(PaymentRefund.objects.get().status, 'REQUESTED')
        self.assertEqual(self.refund('refund-key-2', amount='1.00').status_code, 400)
        self.razorpay.error = None
        self.let_a_minute_pass()
        self.assertEqual(self.refund().data['status'], 'PENDING')
        self.assertEqual(list(self.razorpay.refunds), ['refund-key-1'])

    def test_a_refusal_by_razorpay_frees_the_amount(self):
        with self.razorpay_refuses('Not enough balance'):
            self.assertEqual(self.refund().status_code, 400)
        self.assertEqual(PaymentRefund.objects.get().status, 'FAILED')
        self.assertEqual(self.refund('refund-key-2').status_code, 201)

    def razorpay_refuses(self, reason):
        return patch.object(self.razorpay.payment, 'refund', side_effect=BadRequestError(reason))

    def let_a_minute_pass(self):
        PaymentRefund.objects.update(updated_at=timezone.now() - timedelta(minutes=1))

    def finish(self, key, status='processed', event_id='evt_1'):
        self.deliver(f'refund.{status}', self.razorpay.finish_refund(key, status), event_id)
        self.sign_in(self.staff_token)

    def test_the_webhook_finishes_a_refund_whose_answer_was_lost(self):
        self.razorpay.loses_answers = True
        self.assertEqual(self.refund(amount='100.00').status_code, 503)
        self.finish('refund-key-1')
        refund = PaymentRefund.objects.get()
        self.assertEqual((refund.idempotency_key, refund.status), ('refund-key-1', 'PROCESSED'))
        self.assertEqual(refund.attempt.refundable_paise, 32700)

    def test_a_refused_retry_does_not_free_a_refund_that_went_through(self):
        self.razorpay.loses_answers = True
        self.assertEqual(self.refund(amount='400.00').status_code, 503)
        self.let_a_minute_pass()
        with self.razorpay_refuses('Too many requests'):
            self.assertEqual(self.refund(amount='400.00').status_code, 200)
        self.assertEqual(PaymentRefund.objects.get().status, 'PENDING')
        self.assertEqual(self.refund('refund-key-2', amount='400.00').status_code, 400)

    def test_a_refused_repeat_keeps_the_amount_reserved_while_the_first_try_may_be_under_way(self):
        self.razorpay.error = ServerError('timeout')
        self.refund(amount='400.00')
        self.razorpay.error = None
        self.let_a_minute_pass()
        with self.razorpay_refuses('Another request is in progress'):
            self.assertEqual(self.refund(amount='400.00').status_code, 503)
        self.assertEqual(self.refund('refund-key-2', amount='400.00').status_code, 400)
        self.let_a_minute_pass()
        self.assertEqual(self.refund(amount='400.00').status_code, 200)

    def test_an_order_can_be_refunded_after_an_extra_payment_was_given_back(self):
        # The extra payment is the older one: its bank was slow to collect the money.
        self.sign_in()
        self.order = self.place_order()
        payment_id = self.start(self.order).data['id']
        slow = self.razorpay.pay('order_2', 'pay_slow', status='failed', captured=False)
        self.deliver('payment.failed', {'payment': slow}, 'evt_1')
        self.razorpay.pay('order_2', 'pay_good')
        self.confirm(payment_id, 'pay_good', order_id='order_2')
        self.deliver('payment.captured', {
            'payment': self.razorpay.pay('order_2', 'pay_slow'),
        }, 'evt_2')
        self.sign_in(self.staff_token)
        self.assertEqual(self.refund('refund-key-1').status_code, 201)
        self.assertEqual(self.razorpay.refunds['refund-key-1']['payment_id'], 'pay_slow')
        # A second click on the same alert must not give the order away.
        careless = self.refund('refund-key-2')
        self.assertEqual(careless.status_code, 400)
        self.assertIn('give the amount', careless.data['detail'])
        self.assertEqual(self.refund('refund-key-3', amount='427.00').status_code, 201)
        self.assertEqual(self.razorpay.refunds['refund-key-3']['payment_id'], 'pay_good')
        self.assertEqual(self.refund('refund-key-4').status_code, 400)

    def test_a_failed_refund_can_be_made_again_and_is_shown(self):
        self.refund()
        self.finish('refund-key-1', 'failed')
        self.assertEqual(self.alerts(), [
            f'{self.order.code} had a refund fail: ₹427.00 has not gone back to the customer',
        ])
        self.assertEqual(self.refund().status_code, 400)
        self.assertEqual(self.refund('refund-key-2').status_code, 201)
        self.assertEqual(self.alerts(), [])

    def test_a_smaller_later_refund_does_not_hide_a_failed_one(self):
        self.refund(amount='300.00')
        self.finish('refund-key-1', 'failed')
        self.refund('refund-key-2', amount='10.00')
        self.assertEqual(self.alerts(), [
            f'{self.order.code} had a refund fail: ₹290.00 has not gone back to the customer',
        ])

    def test_a_failed_refund_of_an_extra_payment_is_one_alert_not_two(self):
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', 'pay_2')})
        self.sign_in(self.staff_token)
        self.refund()
        self.finish('refund-key-1', 'failed', 'evt_2')
        self.assertEqual(self.alerts(), [f'{self.order.code} needs a refund of ₹427.00'])

    def test_a_double_click_sends_one_refund(self):
        self.razorpay.error = ServerError('timeout')
        self.refund()
        self.razorpay.error = None
        self.assertEqual(self.refund().status_code, 503)
        self.assertFalse(self.razorpay.refunds)

    def test_a_finished_refund_is_not_reopened_by_an_older_event(self):
        self.refund()
        self.finish('refund-key-1')
        older = {**self.razorpay.refunds['refund-key-1'], 'status': 'pending'}
        self.deliver('refund.created', {
            'payment': self.razorpay.payments['pay_1'], 'refund': older,
        }, 'evt_2')
        self.assertEqual(PaymentRefund.objects.get().status, 'PROCESSED')

    def test_a_double_payment_is_given_back_once_and_the_order_stays_paid(self):
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', 'pay_2')})
        self.sign_in(self.staff_token)
        self.assertEqual(self.alerts(), [f'{self.order.code} needs a refund of ₹427.00'])
        self.refund()
        self.assertEqual(self.razorpay.refunds['refund-key-1']['payment_id'], 'pay_2')
        self.finish('refund-key-1', event_id='evt_2')
        self.assertEqual(self.alerts(), [])

    def test_a_key_of_another_order_is_refused(self):
        self.refund(amount='100.00')
        self.sign_in()
        other = self.place_order()
        payment_id = self.start(other).data['id']
        self.razorpay.pay('order_2', 'pay_2')
        self.confirm(payment_id, 'pay_2', order_id='order_2')
        self.sign_in(self.staff_token)
        self.order = other
        self.assertEqual(self.refund(amount='100.00').status_code, 400)
        self.assertEqual(PaymentRefund.objects.count(), 1)

    def test_only_staff_can_refund(self):
        self.sign_in()
        self.assertEqual(self.refund().status_code, 403)
        self.client.credentials()
        self.assertEqual(self.refund().status_code, 401)
        self.assertFalse(PaymentRefund.objects.exists())

    def test_an_order_without_an_online_payment_has_nothing_to_refund(self):
        self.sign_in()
        self.order = self.place_order(method='COD')
        self.start(self.order)
        self.sign_in(self.staff_token)
        self.assertEqual(self.refund().status_code, 400)

    def test_a_short_key_or_a_zero_amount_is_refused(self):
        self.assertIn('request_key', self.refund('short').data)
        self.assertIn('amount', self.refund(amount='0.00').data)
        self.assertFalse(PaymentRefund.objects.exists())

    def test_the_dashboard_lists_a_cancelled_order_until_its_money_is_on_its_way_back(self):
        self.assertEqual(self.alerts(), [])
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.CANCELLED)
        self.assertEqual(self.alerts(), [f'{self.order.code} needs a refund of ₹427.00'])
        self.razorpay.error = ServerError('timeout')
        self.refund()
        self.assertIn('send it again with the key refund-key-1', self.alerts()[0])
        self.razorpay.error = None
        self.let_a_minute_pass()
        self.refund()
        self.assertEqual(self.alerts(), [])

    def alerts(self):
        alerts = self.client.get('/api/staff/dashboard/').data['alerts']
        return [row['message'] for row in alerts if row['kind'] == 'PAYMENT']
