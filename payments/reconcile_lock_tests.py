"""The lock of the payment check: run by tests/test_server_on_postgres.py only.

It is a PostgreSQL lock, so the file is not named tests_*.py: `manage.py test` runs those
on SQLite.
"""

from io import StringIO

from django.core.management import call_command
from django.db import connection
from django.test import TransactionTestCase

from .models import ReconcileHeartbeat
from .reconcile_watch import only_run


class ReconcileLockTests(TransactionTestCase):
    def check_payments(self):
        out = StringIO()
        call_command('reconcile_payments', stdout=out)
        return out.getvalue()

    def test_a_check_elsewhere_blocks_this_one_until_its_connection_ends(self):
        elsewhere = connection.copy()
        try:
            with only_run(elsewhere) as is_ours:
                self.assertTrue(is_ours)
                self.assertIn('still running', self.check_payments())
                self.assertFalse(ReconcileHeartbeat.objects.exists())
                elsewhere.close()   # the other check died halfway
                self.assertEqual(self.check_payments(), '')
        finally:
            elsewhere.close()
        self.assertTrue(ReconcileHeartbeat.objects.exists())

    def test_the_lock_is_given_back_after_a_check(self):
        self.check_payments()
        elsewhere = connection.copy()
        try:
            with only_run(elsewhere) as is_ours:
                self.assertTrue(is_ours)
        finally:
            elsewhere.close()
