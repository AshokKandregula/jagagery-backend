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
from payments.ledger import ask_razorpay, ask_razorpay_about_refunds, release_unpaid_order
from payments.models import Payment, PaymentAttempt, PaymentRefund

logger = logging.getLogger(__name__)

# An order released in the day after it was placed is still watched for late money. After
# that only the webhook reports it.
WATCH_AFTER_ORDER = timedelta(days=1)


class Command(BaseCommand):
    help = 'Ask Razorpay about unpaid online orders, then cancel those past their time.'

    def handle(self, *args, **options):
        unchecked = [
            order.code for order in self._orders_to_check() if not self._settle(order)
        ]
        self._update_open_refunds()
        for order, problem in payments_needing_attention():
            self.stdout.write(f'{order.code} {problem}')
        if unchecked:
            raise CommandError(f'Razorpay could not be asked about: {", ".join(unchecked)}.')

    def _orders_to_check(self):
        recently_released = Q(
            status=Order.Status.CANCELLED,
            created_at__gte=timezone.now() - WATCH_AFTER_ORDER,
            payment__status=Payment.Status.FAILED,
            payment__razorpay_order_id__isnull=False,
        )
        return Order.objects.filter(Q(payment_due_at__isnull=False) | recently_released)

    def _settle(self, order):
        """Bring one order up to date; False if Razorpay could not be asked."""
        payment = Payment.objects.filter(
            order=order, razorpay_order_id__isnull=False,
        ).first()
        if payment is not None:
            try:
                payment = ask_razorpay(payment)
            except GatewayError as exc:
                logger.error('Order %s could not be checked. %s', order.code, exc)
                return False
            if payment.status == Payment.Status.PAID:
                self.stdout.write(f'{order.code}: paid')
                return True
        if release_unpaid_order(order.pk):
            self.stdout.write(f'{order.code}: released')
        return True

    def _update_open_refunds(self):
        """Refunds finish in days. Without a webhook this is how we hear about it."""
        for attempt in PaymentAttempt.objects.filter(refunds__status__in=[
            PaymentRefund.Status.REQUESTED, PaymentRefund.Status.PENDING,
        ]).distinct():
            try:
                ask_razorpay_about_refunds(attempt)
            except GatewayError as exc:
                logger.error('The refunds of attempt %s could not be checked. %s', attempt.pk, exc)
