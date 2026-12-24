"""The answers to "is it paid?", worked out from plain values."""

from decimal import Decimal

from django.test import SimpleTestCase

from .payment_state import PaymentState, payment_state

NOTHING_RECORDED = {
    'amount': Decimal('427.00'), 'is_paid': False, 'is_cash': False, 'holds_money': False,
    'is_unpaid_online': False, 'may_be_paid': True, 'is_cancelled': False, 'is_delivered': False,
}


class PaymentStateTests(SimpleTestCase):
    def assert_state(self, expected, **changes):
        self.assertEqual(payment_state(**{**NOTHING_RECORDED, **changes}), expected)

    def test_a_proven_payment_is_paid_whatever_happened_to_the_order(self):
        self.assert_state(PaymentState.PAID, is_paid=True)
        self.assert_state(PaymentState.PAID, is_paid=True, is_cancelled=True, holds_money=True)

    def test_an_online_order_with_time_to_pay_awaits_its_payment(self):
        self.assert_state(PaymentState.AWAITING_PAYMENT, is_unpaid_online=True)

    def test_after_its_time_an_unpaid_order_no_longer_asks_for_payment(self):
        self.assert_state(PaymentState.PAYMENT_EXPIRED, is_unpaid_online=True, may_be_paid=False)

    def test_money_that_is_held_is_being_checked_and_never_asked_for_again(self):
        self.assert_state(PaymentState.CHECKING_PAYMENT, is_unpaid_online=True, holds_money=True)
        self.assert_state(PaymentState.CHECKING_PAYMENT, is_cancelled=True, holds_money=True)

    def test_cash_is_due_until_the_parcel_is_delivered(self):
        self.assert_state(PaymentState.DUE_ON_DELIVERY, is_cash=True)
        self.assert_state(PaymentState.PAID_ON_DELIVERY, is_cash=True, is_delivered=True)

    def test_a_cancelled_unpaid_order_is_not_paid(self):
        self.assert_state(PaymentState.NOT_PAID, is_cancelled=True)
        self.assert_state(PaymentState.NOT_PAID, is_cash=True, is_cancelled=True)

    def test_an_online_order_without_any_payment_on_record_is_not_paid(self):
        self.assert_state(PaymentState.NOT_PAID)

    def test_an_order_that_costs_nothing_has_nothing_left_to_pay(self):
        self.assert_state(PaymentState.PAID, amount=Decimal('0.00'))

    def test_the_words_both_shops_show(self):
        self.assertEqual(PaymentState.labels, [
            'Paid', 'Your payment is being checked', 'Not paid yet', 'The time to pay has passed',
            'To pay in cash on delivery', 'Paid in cash on delivery', 'Not paid',
        ])
