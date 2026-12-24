"""Error alerts: they reach the founder, and carry nothing personal."""

import logging
import sys
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch

from django.core import mail
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve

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

    def test_failed_answers_are_told_apart_by_the_kind_of_address(self):
        for path in ('/api/health/jobs/', '/api/orders/1/', '/api/orders/2/'):
            record = logging.LogRecord(
                'django.request', logging.ERROR, __file__, 1, '%s: %s',
                ('Service Unavailable', path), None,
            )
            record.request = RequestFactory().get(path)
            record.request.resolver_match = resolve(path)
            self.handler.handle(record)
        self.assertEqual(len(mail.outbox), 2)

    def test_two_orders_reported_by_one_line_are_two_errors(self):
        for code in ('A-1', 'A-2', 'A-2'):
            self.handler.handle(logging.LogRecord(
                'payments.ledger', logging.ERROR, __file__, 1, 'Order %s: refund it', (code,), None,
            ))
        self.assertEqual(len(mail.outbox), 2)

    def test_a_mail_server_that_fails_breaks_nothing_and_is_tried_again(self):
        with (
            patch('config.alerts.send_mail', side_effect=OSError('timed out')),
            redirect_stderr(StringIO()) as printed,
        ):
            try:
                failure()
            except ValueError:   # Django reports an error while still handling it
                self.handler.handle(record_of(failure))
        self.assertIn('OSError', printed.getvalue())
        self.assertNotIn(PHONE, printed.getvalue())
        self.now += 59
        self.handler.handle(record_of(failure))
        self.assertEqual(mail.outbox, [])   # left alone for a minute, so requests do not queue
        self.now += 1
        self.handler.handle(record_of(failure))
        self.assertEqual(len(mail.outbox), 1)

    def test_an_outage_sends_five_mails_and_the_last_one_says_so(self):
        for number in range(40):
            self.handler.handle(logging.LogRecord(
                'payments', logging.ERROR, __file__, 1, 'Order %s not checked', (number,), None,
            ))
        self.assertEqual(len(mail.outbox), 5)
        self.assertNotIn('only in the server', mail.outbox[3].body)
        self.assertIn('only in the server', mail.outbox[4].body)

    def test_a_log_line_that_cannot_be_written_breaks_nothing(self):
        with redirect_stderr(StringIO()) as printed:
            self.handler.handle(logging.LogRecord(
                'payments', logging.ERROR, __file__, 1, 'Order %d', ('A-1',), None,
            ))
        self.assertIn('TypeError', printed.getvalue())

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

        record = record_of(chained)
        logging.Formatter().format(record)   # another handler came first and left its traceback
        text = PlaceFormatter('{levelname} {message}', style='{').format(record)
        self.assertIn('ERROR Internal Server Error: /api/orders/', text)
        self.assertIn('RuntimeError', text)
        self.assertIn('ValueError', text)
        self.assertNotIn(PHONE, text)
