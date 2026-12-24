"""check_razorpay: what a server's Razorpay settings still lack, without printing any."""

from io import StringIO

from django.core.management import CommandError, call_command
from django.test import override_settings
from razorpay.errors import BadRequestError, ServerError

from .models import RazorpayEvent
from .testing import KEY_SECRET, WEBHOOK_SECRET, RazorpayTestCase

LIVE_KEY = 'rzp_live_onlyfortests'
TEST_KEY = 'rzp_test_onlyfortests'


@override_settings(DEBUG=False, ALLOWED_HOSTS=['shop.example.com', 'testserver'])
class CheckRazorpayTests(RazorpayTestCase):
    def check(self, key_id=LIVE_KEY, **changes):
        """The command's words, and whether it found something to fix."""
        out = StringIO()
        with override_settings(RAZORPAY_KEY_ID=key_id, **changes):
            try:
                call_command('check_razorpay', stdout=out)
            except CommandError as exc:
                return f'{out.getvalue()}{exc}', True
        return out.getvalue(), False

    def test_a_live_server_with_everything_set_passes(self):
        RazorpayEvent.objects.create(event_id='e1', event_type='order.paid', outcome='PROCESSED')
        text, must_fix = self.check()
        self.assertFalse(must_fix, text)
        self.assertIn('LIVE: real money', text)
        self.assertIn('Razorpay accepts the keys', text)
        self.assertIn('https://shop.example.com/api/payments/webhooks/razorpay/', text)
        self.assertIn('last arrived', text)

    def test_test_keys_are_fine_and_said_to_be_test(self):
        text, must_fix = self.check(TEST_KEY)
        self.assertFalse(must_fix, text)
        self.assertIn('TEST: no real money', text)

    def test_no_part_of_a_secret_is_printed(self):
        text, _ = self.check()
        for secret in (KEY_SECRET, WEBHOOK_SECRET, LIVE_KEY):
            self.assertNotIn(secret, text)

    def test_what_is_missing_must_be_fixed(self):
        for name, words in {
            'RAZORPAY_KEY_SECRET': 'RAZORPAY_KEY_SECRET is empty',
            'RAZORPAY_WEBHOOK_SECRET': 'RAZORPAY_WEBHOOK_SECRET is empty',
        }.items():
            with self.subTest(name):
                text, must_fix = self.check(**{name: ''})
                self.assertTrue(must_fix)
                self.assertIn(words, text)

    def test_a_key_of_neither_kind_must_be_fixed(self):
        text, must_fix = self.check('something-else')
        self.assertTrue(must_fix)
        self.assertIn('rzp_live_', text)

    def test_live_keys_on_a_development_server_must_be_fixed(self):
        text, must_fix = self.check(DEBUG=True)
        self.assertTrue(must_fix)
        self.assertIn('DEBUG', text)

    def test_keys_razorpay_refuses_or_cannot_judge_must_be_fixed(self):
        for error in (BadRequestError('Authentication failed'), ServerError('down')):
            self.razorpay.error = error
            with self.subTest(type(error).__name__):
                text, must_fix = self.check()
                self.assertTrue(must_fix)
                self.assertIn(str(error), text)

    def test_a_webhook_that_never_came_and_an_old_secret_are_only_mentioned(self):
        text, must_fix = self.check(RAZORPAY_WEBHOOK_SECRET_PREVIOUS='old')
        self.assertFalse(must_fix)
        self.assertIn('No webhook has ever arrived', text)
        self.assertIn('RAZORPAY_WEBHOOK_SECRET_PREVIOUS', text)
