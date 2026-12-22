"""Razorpay's calls to our webhook: signed, repeated, early, late and broken."""

from unittest.mock import patch

from django.test import override_settings

from orders.models import Order

from .models import Payment, PaymentAttempt, PaymentRefund, RazorpayEvent
from .testing import WEBHOOK_SECRET, RazorpayTestCase


class WebhookTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_order()
        self.payment = Payment.objects.get(pk=self.start(self.order).data['id'])

    def status(self):
        self.payment.refresh_from_db()
        return self.payment.status

    def test_a_signed_event_pays_the_order_without_the_customers_callback(self):
        entity = self.razorpay.pay('order_1')
        response = self.deliver('order.paid', {'payment': entity})
        self.assertEqual((response.status_code, response.data), (200, {'outcome': 'PROCESSED'}))
        self.assertEqual(self.status(), 'PAID')
        self.order.refresh_from_db()
        self.assertIsNone(self.order.payment_due_at)

    def test_the_same_event_twice_is_handled_once(self):
        entity = self.razorpay.pay('order_1')
        self.deliver('payment.captured', {'payment': entity})
        paid_at = Payment.objects.get().paid_at
        response = self.deliver('payment.captured', {'payment': entity})
        self.assertEqual(response.data, {'outcome': 'DUPLICATE'})
        self.assertEqual(Payment.objects.get().paid_at, paid_at)
        self.assertEqual(RazorpayEvent.objects.count(), 1)

    def test_the_callback_after_the_webhook_changes_nothing(self):
        entity = self.razorpay.pay('order_1')
        self.deliver('order.paid', {'payment': entity})
        paid_at = Payment.objects.get().paid_at
        self.assertEqual(self.confirm(self.payment.id).data['status'], 'PAID')
        self.assertEqual(Payment.objects.get().paid_at, paid_at)
        self.assertEqual(PaymentAttempt.objects.count(), 1)

    def test_a_late_failure_never_unpays_an_order(self):
        paid = self.razorpay.pay('order_1')
        self.deliver('order.paid', {'payment': paid}, event_id='evt_1')
        for number, payment_id in enumerate(('pay_1', 'pay_0'), start=2):
            late = {**paid, 'id': payment_id, 'status': 'failed', 'captured': False}
            self.deliver('payment.failed', {'payment': late}, event_id=f'evt_{number}')
        self.assertEqual(self.status(), 'PAID')
        self.assertEqual(PaymentAttempt.objects.get(razorpay_payment_id='pay_1').status, 'CAPTURED')

    def test_a_failure_then_a_success_pays_the_order(self):
        failed = self.razorpay.pay('order_1', 'pay_0', status='failed', captured=False)
        self.deliver('payment.failed', {'payment': failed}, event_id='evt_1')
        self.assertEqual(self.status(), 'FAILED')
        self.deliver('order.paid', {'payment': self.razorpay.pay('order_1')}, event_id='evt_2')
        self.assertEqual(self.status(), 'PAID')

    def test_a_wrong_amount_does_not_pay_the_order(self):
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', amount=100)})
        self.assertEqual(self.status(), 'PENDING')

    def test_a_bad_signature_is_refused_and_nothing_is_stored(self):
        response = self.deliver(
            'order.paid', {'payment': self.razorpay.pay('order_1')}, secret='someone-else',
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.status(), 'PENDING')
        self.assertFalse(RazorpayEvent.objects.exists())

    def test_the_previous_secret_works_only_while_it_is_set(self):
        entity = self.razorpay.pay('order_1')
        rotated = {'RAZORPAY_WEBHOOK_SECRET': 'new', 'RAZORPAY_WEBHOOK_SECRET_PREVIOUS': ''}
        with override_settings(**rotated):
            refused = self.deliver('order.paid', {'payment': entity})
        self.assertEqual(refused.status_code, 400)
        rotated['RAZORPAY_WEBHOOK_SECRET_PREVIOUS'] = WEBHOOK_SECRET
        with override_settings(**rotated):
            accepted = self.deliver('order.paid', {'payment': entity})
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(self.status(), 'PAID')

    def test_an_event_that_failed_half_way_is_handled_when_it_comes_again(self):
        entity = self.razorpay.pay('order_1')
        self.client.raise_request_exception = False
        with patch('payments.ledger._mark_paid', side_effect=RuntimeError('database gone')):
            self.assertEqual(self.deliver('order.paid', {'payment': entity}).status_code, 500)
        self.assertFalse(RazorpayEvent.objects.exists())
        self.assertFalse(PaymentAttempt.objects.exists())
        self.assertEqual(self.deliver('order.paid', {'payment': entity}).status_code, 200)
        self.assertEqual(self.status(), 'PAID')

    def test_events_that_are_not_ours_are_noted_and_ignored(self):
        stranger = {**self.razorpay.pay('order_1'), 'order_id': 'order_9'}
        unrelated = {**stranger, 'order_id': None}
        for number, (event, entity) in enumerate(
            (('order.paid', stranger), ('payment.captured', unrelated), ('invoice.paid', stranger)),
        ):
            response = self.deliver(event, {'payment': entity}, event_id=f'evt_{number}')
            self.assertEqual(response.data, {'outcome': 'IGNORED'}, event)
        self.assertEqual(self.status(), 'PENDING')

    def test_a_signed_event_without_its_payment_is_refused(self):
        self.assertEqual(self.deliver('order.paid', {}).status_code, 400)
        self.assertEqual(self.deliver('order.paid', {'payment': {'id': 'pay_1'}}).status_code, 400)
        self.assertFalse(RazorpayEvent.objects.exists())

    def test_an_event_without_its_id_is_refused(self):
        entity = self.razorpay.pay('order_1')
        self.assertEqual(
            self.deliver('order.paid', {'payment': entity}, event_id='').status_code, 400,
        )
        self.assertEqual(self.status(), 'PENDING')

    def test_money_that_arrives_after_the_order_was_cancelled_is_recorded_not_packed(self):
        Order.objects.update(status=Order.Status.CANCELLED, payment_due_at=None)
        self.deliver('order.paid', {'payment': self.razorpay.pay('order_1')})
        self.assertEqual(self.status(), 'PAID')
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.CANCELLED)
        self.assertEqual(Payment.objects.refund_due().get().owed_paise, 42700)

    def test_a_refund_made_in_the_razorpay_dashboard_is_recorded_once(self):
        payment = self.razorpay.pay('order_1')
        refund = {
            'id': 'rfnd_9', 'payment_id': 'pay_1', 'amount': 5000,
            'status': 'processed', 'receipt': None,
        }
        entities = {'payment': payment, 'refund': refund}
        self.deliver('refund.processed', entities, event_id='evt_1')
        self.deliver('refund.created', {
            **entities, 'refund': {**refund, 'status': 'pending'},
        }, event_id='evt_2')
        stored = PaymentRefund.objects.get()
        self.assertEqual((stored.amount_paise, stored.status), (5000, 'PROCESSED'))
