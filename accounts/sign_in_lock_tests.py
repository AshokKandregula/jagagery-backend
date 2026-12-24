"""Sign-in requests at the same moment: run by tests/test_sign_in_on_postgres.py only.

They need PostgreSQL row locks, so the file is not named tests_*.py: `manage.py test` runs
those on SQLite.
"""

import time
from concurrent.futures import ThreadPoolExecutor

from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from .models import OtpCode, SignInLock
from .sign_in_codes import LOCK_ROWS
from .testing import ask_for_code

PHONE = '+919845022319'
TOGETHER = 8


class SignInAtTheSameMomentTests(TransactionTestCase):
    client_class = APIClient

    def post(self, path, body):
        """One request, on a database connection of its own."""
        try:
            return APIClient().post(path, body, format='json').status_code
        finally:
            connection.close()

    def all_at_once(self, rows, path, body):
        """Send the requests while `rows` are locked, and let go once every one waits."""
        with ThreadPoolExecutor(TOGETHER) as pool:
            with transaction.atomic():
                list(rows.select_for_update())
                sent = [pool.submit(self.post, path, body) for _ in range(TOGETHER)]
                self.wait_until_blocked(TOGETHER)
            return [request.result() for request in sent]

    def wait_until_blocked(self, requests):
        """Return once this many requests wait for a lock, so that they really overlap."""
        give_up_at = time.monotonic() + 10
        blocked = 0
        while blocked < requests:
            self.assertLess(time.monotonic(), give_up_at, f'{blocked} of {requests} are waiting')
            time.sleep(0.02)
            with connection.cursor() as cursor:
                cursor.execute('SELECT count(DISTINCT pid) FROM pg_locks WHERE NOT granted')
                blocked = cursor.fetchone()[0]

    def test_only_one_of_many_requests_gets_a_code(self):
        SignInLock.objects.bulk_create(SignInLock(pk=number) for number in range(LOCK_ROWS))
        with override_settings(DEBUG=True), self.assertLogs('accounts.sms', 'WARNING') as window:
            answers = self.all_at_once(
                SignInLock.objects.all(), '/api/auth/otp/request/', {'phone': PHONE},
            )
        self.assertEqual(sorted(answers), [201] + [429] * (TOGETHER - 1))
        self.assertEqual(len(window.output), 1)

    def test_wrong_tries_at_the_same_moment_are_all_counted(self):
        code = ask_for_code(self, PHONE)
        wrong = '000000' if code != '000000' else '111111'
        body = {'phone': PHONE, 'code': wrong, 'consent_fulfilment': True}
        answers = self.all_at_once(OtpCode.objects.all(), '/api/auth/otp/verify/', body)
        self.assertEqual(answers, [400] * TOGETHER)
        self.assertEqual(OtpCode.objects.get().wrong_tries, 5)
        self.assertEqual(self.post('/api/auth/otp/verify/', {**body, 'code': code}), 400)

    def test_the_right_code_signs_in_once(self):
        code = ask_for_code(self, PHONE)
        body = {'phone': PHONE, 'code': code, 'consent_fulfilment': True}
        answers = self.all_at_once(OtpCode.objects.all(), '/api/auth/otp/verify/', body)
        self.assertEqual(sorted(answers), [200] + [400] * (TOGETHER - 1))
