"""The calls we make through the real Razorpay SDK, with its HTTP session replaced."""

import json
from unittest.mock import Mock, patch

import razorpay
from django.test import SimpleTestCase

from . import gateway


class GatewayCallTests(SimpleTestCase):
    def setUp(self):
        self.session = Mock()
        client = razorpay.Client(session=self.session, auth=('id', 'secret'))
        self.enterContext(patch('payments.gateway.get_client', return_value=client))

    def answer(self, method, body, status=200):
        call = getattr(self.session, method)
        call.return_value = Mock(status_code=status, json=Mock(return_value=body))
        return call

    def test_an_order_is_opened_for_the_amount_and_captured_at_once(self):
        call = self.answer('post', {'id': 'order_1'})
        opened = gateway.create_order(amount_paise=42700, currency='INR', receipt='VAJ-1')
        self.assertEqual(opened, 'order_1')
        self.assertTrue(call.call_args.args[0].endswith('/v1/orders'))
        self.assertEqual(json.loads(call.call_args.kwargs['data']), {
            'amount': 42700, 'currency': 'INR', 'receipt': 'VAJ-1', 'payment_capture': 1,
        })
        self.assertEqual(call.call_args.kwargs['timeout'], 10)

    def test_a_refund_carries_its_key_in_the_header_and_as_the_receipt(self):
        call = self.answer('post', {
            'id': 'rfnd_1', 'payment_id': 'pay_1', 'amount': 100, 'status': 'pending',
        })
        gateway.refund(razorpay_payment_id='pay_1', amount_paise=100, key='refund-key-1')
        self.assertTrue(call.call_args.args[0].endswith('/v1/payments/pay_1/refund'))
        self.assertEqual(
            call.call_args.kwargs['headers']['X-Refund-Idempotency'], 'refund-key-1',
        )
        self.assertEqual(
            json.loads(call.call_args.kwargs['data']), {'amount': 100, 'receipt': 'refund-key-1'},
        )

    def test_payments_and_refunds_are_read_from_their_own_addresses(self):
        call = self.answer('get', {'items': []})
        gateway.fetch_order_payments('order_1')
        self.assertTrue(call.call_args.args[0].endswith('/v1/orders/order_1/payments'))
        gateway.fetch_refunds('pay_1')
        self.assertTrue(call.call_args.args[0].endswith('/v1/payments/pay_1/refunds'))
        self.assertEqual(call.call_args.kwargs['params'], {'count': 100})

    def test_a_refusal_and_a_breakdown_are_told_apart(self):
        self.answer('get', {'error': {'code': 'BAD_REQUEST_ERROR', 'description': 'No'}}, 400)
        with self.assertRaises(gateway.GatewayRejected):
            gateway.fetch_payment('pay_1')
        self.answer('get', {'error': {'code': 'SERVER_ERROR'}}, 500)
        with self.assertRaises(gateway.GatewayUnavailable):
            gateway.fetch_payment('pay_1')

    def test_a_payment_in_a_state_we_do_not_know_is_an_error_not_a_guess(self):
        self.answer('get', {
            'id': 'pay_1', 'order_id': 'order_1', 'amount': 1, 'currency': 'INR', 'status': 'new',
        })
        with self.assertRaises(gateway.MalformedEntity):
            gateway.fetch_payment('pay_1')
