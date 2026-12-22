"""Unit tests for what failed refunds still owe the customer."""

from datetime import datetime, timedelta

from django.test import SimpleTestCase

from .refund_debt import unreturned_paise


def at(minute):
    return datetime(2026, 1, 1) + timedelta(minutes=minute)


class UnreturnedPaiseTests(SimpleTestCase):
    def test_refunds_that_did_not_fail_leave_nothing_owed(self):
        self.assertEqual(unreturned_paise([]), 0)
        self.assertEqual(unreturned_paise([(100, at(1), None)]), 0)

    def test_failing_twice_owes_the_money_once_and_a_success_clears_it(self):
        tries = [(100, at(1), at(2)), (100, at(3), at(4))]
        self.assertEqual(unreturned_paise(tries), 100)
        self.assertEqual(unreturned_paise([*tries, (100, at(5), None)]), 0)

    def test_a_smaller_later_refund_pays_off_only_its_own_amount(self):
        self.assertEqual(unreturned_paise([(300, at(1), at(2)), (10, at(3), None)]), 290)

    def test_a_refund_sent_before_the_failure_does_not_make_up_for_it(self):
        self.assertEqual(unreturned_paise([(100, at(1), at(9)), (327, at(2), None)]), 100)

    def test_two_separate_failures_add_up(self):
        self.assertEqual(unreturned_paise([(100, at(1), at(8)), (50, at(2), at(9))]), 150)
