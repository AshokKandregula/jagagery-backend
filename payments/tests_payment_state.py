"""The five answers to "is it paid?", worked out from plain values."""

from decimal import Decimal

from django.test import SimpleTestCase

from .payment_state import PaymentState, payment_state

UNPAID_ONLINE = {
    'is_paid': False, 'is_cash': False, 'order_status': 'PENDING', 'is_awaiting_payment': False,
    'amount': Decimal('427.00'),
}


class PaymentStateTests(SimpleTestCase):
    def assert_state(self, expected, **changes):
        self.assertEqual(payment_state(**{**UNPAID_ONLINE, **changes}), expected)

    def test_a_proven_payment_is_paid_whatever_happened_to_the_order(self):
        self.assert_state(PaymentState.PAID, is_paid=True)
        self.assert_state(PaymentState.PAID, is_paid=True, order_status='CANCELLED')

    def test_an_online_order_with_time_to_pay_awaits_its_payment(self):
        self.assert_state(PaymentState.AWAITING_PAYMENT, is_awaiting_payment=True)

    def test_cash_is_due_until_the_parcel_is_delivered(self):
        for status in ('PENDING', 'PACKED', 'SHIPPED'):
            self.assert_state(PaymentState.DUE_ON_DELIVERY, is_cash=True, order_status=status)
        self.assert_state(PaymentState.PAID_ON_DELIVERY, is_cash=True, order_status='DELIVERED')

    def test_a_cancelled_unpaid_order_is_not_paid(self):
        self.assert_state(PaymentState.NOT_PAID, order_status='CANCELLED')
        self.assert_state(PaymentState.NOT_PAID, is_cash=True, order_status='CANCELLED')

    def test_an_online_order_without_any_payment_on_record_is_not_paid(self):
        self.assert_state(PaymentState.NOT_PAID)

    def test_an_order_that_costs_nothing_has_nothing_left_to_pay(self):
        self.assert_state(PaymentState.PAID, amount=Decimal('0.00'))
