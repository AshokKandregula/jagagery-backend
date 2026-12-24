"""Error alerts: they reach the founder, and carry nothing personal."""

import logging
import sys

from django.core import mail
from django.test import RequestFactory, SimpleTestCase, override_settings

from .alerts import AlertEmailHandler, PlaceFormatter

PHONE = '+919000000001'


def failure(phone=PHONE):
    raise ValueError(f'Key (phone)=({phone}) already exists.')


def record_of(error):
    try:
        error()
    except Exception:
        record = logging.LogRecord(
            'django.request', logging.ERROR, __file__, 1, '%s: %s',
            ('Internal Server Error', '/api/orders/'), sys.exc_info(),
        )
    record.request = RequestFactory().post(
        '/api/orders/', {'phone': PHONE}, HTTP_AUTHORIZATION='Token secret-token',
    )
    return record


@override_settings(ALERT_EMAILS=['founder@example.com'])
class AlertEmailTests(SimpleTestCase):
    def setUp(self):
        self.now = 1000.0
        self.handler = AlertEmailHandler(clock=lambda: self.now)

    def test_an_error_is_mailed_with_the_place_and_nothing_personal(self):
        self.handler.handle(record_of(failure))
        message = mail.outbox[0]
        self.assertEqual(message.to, ['founder@example.com'])
        self.assertIn('/api/orders/', message.subject)
        self.assertIn('ValueError', message.body)
        self.assertIn('tests_alerts.py', message.body)
        self.assertIn('in failure', message.body)
        for secret in (PHONE, 'secret-token'):
            self.assertNotIn(secret, message.subject + message.body)

    def test_the_same_error_is_mailed_once_in_ten_minutes(self):
        self.handler.handle(record_of(failure))
        self.now += 599
        self.handler.handle(record_of(failure))
        self.assertEqual(len(mail.outbox), 1)
        self.now += 1
        self.handler.handle(record_of(failure))
        self.assertEqual(len(mail.outbox), 2)

    def test_a_different_error_is_mailed_at_once(self):
        self.handler.handle(record_of(failure))
        self.handler.handle(record_of(lambda: 1 / 0))
        self.assertEqual(len(mail.outbox), 2)

    def test_failed_answers_from_two_addresses_are_two_errors(self):
        for path in ('/api/health/jobs/', '/api/payments/', '/api/payments/'):
            record = logging.LogRecord(
                'django.request', logging.ERROR, __file__, 1, '%s: %s',
                ('Service Unavailable', path), None,
            )
            record.request = RequestFactory().get(path)
            self.handler.handle(record)
        self.assertEqual(len(mail.outbox), 2)

    @override_settings(ALERT_EMAILS=[])
    def test_without_an_address_nothing_is_sent(self):
        self.handler.handle(record_of(failure))
        self.assertEqual(mail.outbox, [])


class PlaceFormatterTests(SimpleTestCase):
    def test_the_log_names_the_error_and_its_cause_without_their_messages(self):
        def chained():
            try:
                failure()
            except ValueError as exc:
                raise RuntimeError(f'could not save {PHONE}') from exc

        text = PlaceFormatter('{levelname} {message}', style='{').format(record_of(chained))
        self.assertIn('ERROR Internal Server Error: /api/orders/', text)
        self.assertIn('RuntimeError', text)
        self.assertIn('ValueError', text)
        self.assertNotIn(PHONE, text)
