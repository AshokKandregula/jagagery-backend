"""Unit tests for the pure payment rules: signatures, paise and UPI masking."""

from decimal import Decimal

from django.test import SimpleTestCase

from .gateway import mask_upi_id
from .paise import from_paise, to_paise
from .signatures import checkout_signature_ok, webhook_signature_ok
from .testing import sign


class CheckoutSignatureTests(SimpleTestCase):
    def _ok(self, signature, secret='s1'):
        return checkout_signature_ok(
            razorpay_order_id='order_1', razorpay_payment_id='pay_1',
            signature=signature, secret=secret,
        )

    def test_the_signature_of_this_order_and_payment_is_accepted(self):
        self.assertTrue(self._ok(sign(b'order_1|pay_1', 's1')))

    def test_a_signature_for_another_order_is_refused(self):
        self.assertFalse(self._ok(sign(b'order_2|pay_1', 's1')))

    def test_a_signature_that_is_not_plain_ascii_is_refused_not_an_error(self):
        self.assertFalse(self._ok('é' * 64))

    def test_nothing_is_valid_without_a_secret(self):
        self.assertFalse(self._ok(sign(b'order_1|pay_1', ''), secret=''))


class WebhookSignatureTests(SimpleTestCase):
    def test_the_current_and_the_previous_secret_are_accepted(self):
        for secret in ('new', 'old'):
            self.assertTrue(webhook_signature_ok(b'{}', sign(b'{}', secret), ['new', 'old']))

    def test_any_other_secret_is_refused(self):
        self.assertFalse(webhook_signature_ok(b'{}', sign(b'{}', 'other'), ['new', 'old']))

    def test_an_empty_secret_never_matches(self):
        self.assertFalse(webhook_signature_ok(b'{}', sign(b'{}', ''), ['', '']))


class PaiseTests(SimpleTestCase):
    def test_rupees_become_whole_paise_and_back(self):
        self.assertEqual(to_paise(Decimal('389.20')), 38920)
        self.assertEqual(from_paise(38920), Decimal('389.20'))

    def test_part_of_a_paisa_is_an_error_not_a_rounding(self):
        with self.assertRaises(ValueError):
            to_paise(Decimal('1.005'))


class MaskUpiIdTests(SimpleTestCase):
    def test_only_the_first_letter_and_the_bank_handle_stay(self):
        self.assertEqual(mask_upi_id('lakshmi.k@okbank'), 'l***@okbank')

    def test_an_id_without_a_handle_is_hidden_completely(self):
        self.assertEqual(mask_upi_id('9000000001'), '***')

    def test_no_id_stays_empty(self):
        self.assertEqual(mask_upi_id(None), '')
