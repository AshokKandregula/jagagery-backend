"""Staff refunds: never more than was paid, never twice for one request."""

from django.contrib.auth import get_user_model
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
        self.assertEqual(self.refund().data['status'], 'PENDING')
        self.assertEqual(list(self.razorpay.refunds), ['refund-key-1'])

    def test_a_refusal_by_razorpay_frees_the_amount(self):
        self.razorpay.error = BadRequestError('Not enough balance')
        self.assertEqual(self.refund().status_code, 400)
        self.assertEqual(PaymentRefund.objects.get().status, 'FAILED')
        self.razorpay.error = None
        self.assertEqual(self.refund('refund-key-2').status_code, 201)

    def test_the_webhook_finishes_our_own_refund(self):
        self.refund()
        self.deliver('refund.processed', {
            'payment': self.razorpay.payments['pay_1'],
            'refund': {**self.razorpay.refunds['refund-key-1'], 'status': 'processed'},
        })
        self.assertEqual(PaymentRefund.objects.get().status, 'PROCESSED')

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

    def test_the_dashboard_lists_a_cancelled_order_until_its_money_is_returned(self):
        Order.objects.filter(pk=self.order.pk).update(status=Order.Status.CANCELLED)
        self.assertEqual(self.refund_alerts(), [
            f'{self.order.code} needs a refund of ₹427.00',
        ])
        self.refund()
        self.assertEqual(self.refund_alerts(), [])

    def refund_alerts(self):
        alerts = self.client.get('/api/staff/dashboard/').data['alerts']
        return [row['message'] for row in alerts if row['kind'] == 'REFUND_DUE']
