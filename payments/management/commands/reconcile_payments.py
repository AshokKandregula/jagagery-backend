"""Find payments we never heard about, and release online orders nobody paid.

Schedule it every five to ten minutes, or let it repeat itself with --every. A second
check started while one is running does nothing.
"""

import logging
import time
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.db.models import Q
from django.utils import timezone

from orders.models import Order
from payments.attention import payments_needing_attention
from payments.gateway import GatewayError
from payments.ledger import ask_razorpay, release_unpaid_order
from payments.models import Payment, PaymentAttempt, PaymentRefund
from payments.reconcile_watch import only_run, record_finished_run
from payments.refunds import follow_up_refunds

logger = logging.getLogger(__name__)

# An order released in the day after it was placed is still watched for late money. After
# that only the webhook reports it.
WATCH_AFTER_ORDER = timedelta(days=1)
# A second window left open can still charge the customer again after the order is paid.
WATCH_AFTER_PAID = timedelta(hours=1)
# Slower than this and two missed checks would already count as late (reconcile_watch.LATE_AFTER).
SLOWEST_PACE_MINUTES = 10


class Command(BaseCommand):
    help = 'Ask Razorpay about unpaid online orders, then cancel those past their time.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--every', type=int, metavar='MINUTES',
            help='Keep running and check this often, for a host without a scheduler.',
        )

    def handle(self, *args, every=None, **options):
        if every is None:
            self._check_alone()
            return
        if not 1 <= every <= SLOWEST_PACE_MINUTES:
            raise CommandError(f'--every must be between 1 and {SLOWEST_PACE_MINUTES} minutes.')
        while True:
            self._check_and_carry_on()
            time.sleep(every * 60)

    def _check_and_carry_on(self):
        """One check of many. Whatever goes wrong is reported, and the next one still runs."""
        try:
            self._check_alone()
        except CommandError as exc:
            self.stderr.write(str(exc))
        finally:
            self.stdout.flush()
            connection.close()   # a broken connection must not reach the next check

    def _check_alone(self):
        try:
            with only_run(connection) as is_ours:
                if is_ours:
                    self._check()
                else:
                    self.stdout.write(
                        'Another payment check is still running, so this one did nothing.')
        except CommandError:
            raise   # each order it is about was logged on its own
        except Exception:
            logger.exception('A payment check crashed.')
            # The log says where. The error itself can quote a customer's row, so it stops here.
            raise CommandError('The payment check crashed. The log says where.') from None

    def _check(self):
        unchecked = [
            order.code for order in self._orders_to_check() if not self._settle(order)
        ]
        unchecked += self._follow_up_refunds()
        for order, problem in payments_needing_attention():
            self.stdout.write(f'{order.code} {problem}')
        record_finished_run()
        if unchecked:
            raise CommandError(f'Razorpay could not be asked about: {", ".join(unchecked)}.')

    def _orders_to_check(self):
        now = timezone.now()
        started_but_unpaid = Q(
            payment__razorpay_order_id__isnull=False,
            payment__status__in=[Payment.Status.PENDING, Payment.Status.FAILED],
        ) & (Q(status=Order.Status.PENDING) | Q(created_at__gte=now - WATCH_AFTER_ORDER))
        recently_paid = Q(payment__paid_at__gte=now - WATCH_AFTER_PAID)
        return Order.objects.filter(
            Q(payment_due_at__isnull=False) | started_but_unpaid | recently_paid,
        )

    def _settle(self, order):
        """Bring one order up to date; False if Razorpay could not be asked."""
        payment = Payment.objects.filter(
            order=order, razorpay_order_id__isnull=False,
        ).first()
        if payment is not None:
            was_paid = payment.status == Payment.Status.PAID
            try:
                payment = ask_razorpay(payment)
            except GatewayError as exc:
                logger.error('Order %s could not be checked. %s', order.code, exc)
                return False
            if payment.status == Payment.Status.PAID:
                if not was_paid:
                    self.stdout.write(f'{order.code}: paid')
                return True
        if release_unpaid_order(order.pk):
            self.stdout.write(f'{order.code}: released')
        return True

    def _follow_up_refunds(self):
        """Refunds take days. Without a webhook this is how we hear how they ended.

        Returns the orders whose refunds could not be checked.
        """
        unchecked = []
        for attempt in PaymentAttempt.objects.filter(refunds__status__in=[
            PaymentRefund.Status.REQUESTED, PaymentRefund.Status.PENDING,
        ]).select_related('payment__order').distinct():
            try:
                follow_up_refunds(attempt)
            except GatewayError as exc:
                code = attempt.payment.order.code
                logger.error('Order %s: its refunds could not be checked. %s', code, exc)
                unchecked.append(code)
        return unchecked
