"""The payment check runs one at a time, says when it last finished, and can repeat itself."""

from contextlib import contextmanager
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.db import connection
from django.utils import timezone
from razorpay.errors import ServerError

from orders.models import Order

from .models import ReconcileHeartbeat
from .reconcile_watch import is_reconcile_late
from .testing import RazorpayTestCase

COMMAND = 'payments.management.commands.reconcile_payments'


class StopLoop(Exception):
    """Ends a repeating check from inside its pause."""


@contextmanager
def somebody_else_runs(_connection):
    yield False


class ReconcileWatchTests(RazorpayTestCase):
    def run_command(self, **options):
        out = StringIO()
        call_command('reconcile_payments', stdout=out, stderr=out, **options)
        return out.getvalue()

    def overdue_order(self, started=False):
        order = self.place_order()
        if started:
            self.start(order)
        Order.objects.filter(pk=order.pk).update(payment_due_at=timezone.now() - timedelta(hours=2))
        return order

    def test_a_second_check_does_nothing_while_one_is_running(self):
        order = self.overdue_order()
        with patch(f'{COMMAND}.only_run', somebody_else_runs):
            self.assertIn('still running', self.run_command())
        order.refresh_from_db()
        self.assertEqual(order.status, 'PENDING')
        self.assertTrue(is_reconcile_late())

    def test_late_from_twenty_minutes_after_the_last_finished_check(self):
        self.assertTrue(is_reconcile_late())
        self.run_command()
        finished = ReconcileHeartbeat.objects.get().finished_at
        self.assertFalse(is_reconcile_late(finished + timedelta(minutes=20)))
        self.assertTrue(is_reconcile_late(finished + timedelta(minutes=20, seconds=1)))

    def test_every_check_moves_the_same_heartbeat(self):
        self.run_command()
        ReconcileHeartbeat.objects.update(finished_at=timezone.now() - timedelta(hours=1))
        self.run_command()
        self.assertEqual(ReconcileHeartbeat.objects.count(), 1)
        self.assertFalse(is_reconcile_late())

    def test_a_check_that_could_not_ask_razorpay_still_counts_as_run(self):
        self.overdue_order(started=True)
        self.razorpay.error = ServerError('down')
        with self.assertRaises(CommandError):
            self.run_command()
        self.assertFalse(is_reconcile_late())

    def test_a_check_that_crashed_does_not_count_as_run(self):
        with patch(f'{COMMAND}.payments_needing_attention', side_effect=RuntimeError):
            with self.assertLogs(COMMAND, 'ERROR'), self.assertRaises(CommandError):
                self.run_command()
        self.assertTrue(is_reconcile_late())

    def test_repeating_goes_on_after_a_failed_check(self):
        order = self.overdue_order()
        with (
            patch(f'{COMMAND}.payments_needing_attention', side_effect=[RuntimeError, []]),
            patch(f'{COMMAND}.time.sleep', side_effect=[None, StopLoop]) as pause,
            patch.object(connection, 'close') as close,
            self.assertLogs(COMMAND, 'ERROR'),
            self.assertRaises(StopLoop),
        ):
            self.run_command(every=5)
        pause.assert_called_with(300)
        self.assertEqual(close.call_count, 2)
        order.refresh_from_db()
        self.assertEqual(order.status, 'CANCELLED')
        self.assertFalse(is_reconcile_late())

    def test_a_pace_that_would_look_late_is_refused(self):
        for minutes in (0, 11):
            with self.assertRaisesMessage(CommandError, 'between 1 and 10'):
                self.run_command(every=minutes)
