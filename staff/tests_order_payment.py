"""What staff see of an order's payment, and what the server says can be refunded next."""

from orders.models import Order
from payments.models import PaymentRefund

from .tests_cancel_order import StaffCancelTestCase


class StaffOrderPaymentTests(StaffCancelTestCase):
    def payment(self):
        return self.read()['payment']

    def test_a_paid_order_shows_its_payment_and_its_attempt(self):
        seen = self.payment()
        self.assertEqual(
            {key: seen[key] for key in (
                'provider', 'provider_display', 'status', 'status_display', 'amount', 'handling_fee',
                'reference', 'refundable_amount', 'is_extra_payment', 'refunds',
            )},
            {
                'provider': 'RAZORPAY', 'provider_display': 'Razorpay', 'status': 'PAID',
                'status_display': 'Paid', 'amount': '427.00', 'handling_fee': '0.00',
                'reference': 'pay_1', 'refundable_amount': '427.00', 'is_extra_payment': False,
                'refunds': [],
            },
        )
        [attempt] = seen['attempts']
        self.assertIsNotNone(attempt.pop('created_at'))
        self.assertEqual(attempt, {
            'reference': 'pay_1', 'amount': '427.00', 'status': 'CAPTURED',
            'status_display': 'Captured', 'method': 'upi', 'error_code': '',
        })

    def test_a_refund_shows_who_asked_why_and_with_which_key(self):
        self.sign_in()
        other = self.place_order()
        payment_id = self.start(other).data['id']
        self.razorpay.pay('order_2', 'pay_2')
        self.confirm(payment_id, 'pay_2', order_id='order_2')
        self.sign_in(self.staff_token)
        self.cancel(other)
        self.refund(amount='100.00', reason='Broken pack')
        seen = self.payment()
        [refund] = seen['refunds']   # not the one of another order
        self.assertEqual(
            {key: refund[key] for key in (
                'amount', 'status', 'reason', 'request_key', 'requested_by_name',
            )},
            {'amount': '100.00', 'status': 'PENDING', 'reason': 'Broken pack',
             'request_key': 'refund-key-1', 'requested_by_name': 'Test Staff'},
        )
        self.assertEqual(seen['refundable_amount'], '327.00')

    def test_the_amount_offered_is_exactly_what_the_server_takes(self):
        self.refund('refund-key-1', amount='100.00')
        left = self.payment()['refundable_amount']
        self.assertEqual(self.refund('refund-key-2', amount='327.01').status_code, 400)
        self.assertEqual(self.refund('refund-key-3', amount=left).status_code, 201)
        self.assertEqual(self.payment()['refundable_amount'], '0.00')

    def test_an_order_paid_twice_offers_the_extra_payment_first(self):
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', 'pay_2')})
        self.sign_in(self.staff_token)
        seen = self.payment()
        self.assertEqual((seen['refundable_amount'], seen['is_extra_payment']), ('427.00', True))
        self.refund('refund-key-1')
        self.assertEqual(self.razorpay.refunds['refund-key-1']['payment_id'], 'pay_2')
        seen = self.payment()
        self.assertEqual((seen['refundable_amount'], seen['is_extra_payment']), ('427.00', False))
        self.assertEqual(self.read()['status'], 'PENDING')

    def test_a_refund_without_an_answer_can_be_sent_again_with_the_key_shown(self):
        self.razorpay.loses_answers = True
        self.assertEqual(self.refund().status_code, 503)
        [refund] = self.payment()['refunds']
        self.assertEqual((refund['status'], refund['request_key']), ('REQUESTED', 'refund-key-1'))
        self.razorpay.loses_answers = False
        self.let_a_minute_pass()
        self.assertEqual(self.refund(refund['request_key']).status_code, 200)
        self.assertEqual(self.sent_back(), [42700])
        self.assertEqual(PaymentRefund.objects.count(), 1)

    def test_cash_and_an_order_without_a_payment_have_nothing_to_refund(self):
        self.sign_in()
        self.order = self.place_order(method='COD')
        self.sign_in(self.staff_token)
        self.assertIsNone(self.payment())
        self.sign_in()
        self.start(self.order)
        self.sign_in(self.staff_token)
        seen = self.payment()
        self.assertEqual(
            (seen['provider'], seen['handling_fee'], seen['refundable_amount'], seen['attempts']),
            ('COD', '25.00', '0.00', []),
        )

    def test_the_list_and_the_customer_do_not_get_it(self):
        [row] = self.client.get('/api/staff/orders/').json()
        self.assertNotIn('payment', row)
        self.sign_in()
        self.assertNotIn('payment', self.client.get(f'/api/orders/{self.order.id}/').json())
        self.assertEqual(self.client.get(f'/api/staff/orders/{self.order.id}/').status_code, 403)
        self.assertEqual(Order.objects.count(), 1)
