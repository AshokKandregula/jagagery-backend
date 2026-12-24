"""check_razorpay: what a server's Razorpay settings still lack, without printing any."""

from datetime import datetime, timezone
from io import StringIO

from django.core.management import CommandError, call_command
from django.test import override_settings
from razorpay.errors import BadRequestError, ServerError

from .models import RazorpayEvent
from .testing import RazorpayTestCase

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
        for day in (1, 2):
            event = RazorpayEvent.objects.create(
                event_id=f'e{day}', event_type='order.paid', outcome='PROCESSED',
            )
            RazorpayEvent.objects.filter(pk=event.pk).update(
                created_at=datetime(2026, 3, day, 9, 30, tzinfo=timezone.utc),
            )
        text, must_fix = self.check()
        self.assertFalse(must_fix, text)
        self.assertIn('LIVE: real money', text)
        self.assertIn('Razorpay accepts the keys', text)
        self.assertIn('https://shop.example.com/api/payments/webhooks/razorpay/', text)
        self.assertIn('last accepted at 2026-03-02 09:30 UTC', text)

    def test_test_keys_are_fine_and_said_to_be_test(self):
        text, must_fix = self.check(TEST_KEY)
        self.assertFalse(must_fix, text)
        self.assertIn('TEST: no real money', text)

    def test_no_part_of_a_secret_is_printed(self):
        refused = BadRequestError('Authentication failed')
        for error in (None, refused):
            self.razorpay.error = error
            text, _ = self.check(
                RAZORPAY_KEY_SECRET='s3cr3tkey', RAZORPAY_WEBHOOK_SECRET='wh00ksecret',
            )
            for part in ('onlyfor', 's3cr', 'wh00'):
                self.assertNotIn(part, text)

    def test_a_server_without_any_key_must_be_fixed(self):
        text, must_fix = self.check(key_id='')
        self.assertTrue(must_fix)
        self.assertIn('RAZORPAY_KEY_ID is empty', text)

    def test_only_an_address_razorpay_can_reach_is_offered(self):
        text, must_fix = self.check(
            ALLOWED_HOSTS=['10.0.0.5', 'localhost', '.example.com', '*', 'shop.example.com'],
        )
        self.assertFalse(must_fix, text)
        self.assertEqual(text.count('https://'), 1)
        text, must_fix = self.check(ALLOWED_HOSTS=['10.0.0.5'])
        self.assertTrue(must_fix)
        self.assertIn('no public address', text)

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
        for error, advice in (
            (BadRequestError('Authentication failed'), 'Check the keys'),
            (ServerError('down'), 'run this again later'),
        ):
            self.razorpay.error = error
            with self.subTest(type(error).__name__):
                text, must_fix = self.check()
                self.assertTrue(must_fix)
                self.assertIn(str(error), text)
                self.assertIn(advice, text)

    def test_a_webhook_that_never_came_and_an_old_secret_are_only_mentioned(self):
        text, must_fix = self.check(RAZORPAY_WEBHOOK_SECRET_PREVIOUS='old')
        self.assertFalse(must_fix)
        self.assertIn('No webhook has been accepted yet', text)
        self.assertIn('RAZORPAY_WEBHOOK_SECRET_PREVIOUS', text)
