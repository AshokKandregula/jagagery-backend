"""Find payments we never heard about, and release online orders nobody paid.

Schedule it every five to ten minutes. Safe to run twice, and at the same time.
"""

import logging
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from orders.models import Order
from payments.attention import payments_needing_attention
from payments.gateway import GatewayError
from payments.ledger import ask_razorpay, release_unpaid_order
from payments.models import Payment, PaymentAttempt, PaymentRefund
from payments.refunds import (
    follow_up_refunds,
    give_back,
    orders_that_give_back_by_themselves,
)

logger = logging.getLogger(__name__)

# An order released in the day after it was placed is still watched for late money. After
# that only the webhook reports it.
WATCH_AFTER_ORDER = timedelta(days=1)
# A second window left open can still charge the customer again after the order is paid.
WATCH_AFTER_PAID = timedelta(hours=1)


class Command(BaseCommand):
    help = 'Ask Razorpay about unpaid online orders, then cancel those past their time.'

    def handle(self, *args, **options):
        unchecked = [
            order.code for order in self._orders_to_check() if not self._settle(order)
        ]
        # Before the follow-up: it closes a refund Razorpay does not know after a day, and
        # one that was never sent must be sent first.
        unchecked += self._give_back_late_money()
        unchecked += self._follow_up_refunds()
        for order, problem in payments_needing_attention():
            self.stdout.write(f'{order.code} {problem}')
        if unchecked:
            codes = ', '.join(dict.fromkeys(unchecked))
            raise CommandError(f'Razorpay could not be asked about: {codes}.')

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

    def _give_back_late_money(self):
        """Money of cancelled orders and of those now paid in cash, and its unanswered refunds.

        Returns the orders Razorpay gave no answer about.
        """
        owed = PaymentAttempt.objects.to_give_back().without_a_failed_refund()
        unanswered = PaymentAttempt.objects.filter(refunds__status=PaymentRefund.Status.REQUESTED)
        orders = orders_that_give_back_by_themselves().filter(
            Q(payment__attempts__in=owed.values('pk'))
            | Q(payment__attempts__in=unanswered.values('pk')),
        ).distinct()
        return [order.code for order in orders if not give_back(order.pk)]
