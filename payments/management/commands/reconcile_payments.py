"""Find payments we never heard about, and release online orders nobody paid.

Schedule it every five to ten minutes. Safe to run twice, and at the same time.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from orders.models import Order
from payments.gateway import GatewayError
from payments.ledger import ask_razorpay, release_unpaid_order
from payments.models import Payment, PaymentAttempt, PaymentRefund
from payments.paise import from_paise

# Money can still arrive this long after an order was released.
WATCH_AFTER_RELEASE = timedelta(days=1)


class Command(BaseCommand):
    help = 'Ask Razorpay about unpaid online orders, then cancel those past their time.'

    def handle(self, *args, **options):
        unchecked = [order.code for order in self._orders() if not self._settle(order)]
        self._report_money_to_look_at()
        if unchecked:
            raise CommandError(f'Razorpay could not be asked about: {", ".join(unchecked)}.')

    def _orders(self):
        recently_released = Q(
            status=Order.Status.CANCELLED,
            created_at__gte=timezone.now() - WATCH_AFTER_RELEASE,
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
            except GatewayError:
                return False
            if payment.status == Payment.Status.PAID:
                self.stdout.write(f'{order.code}: paid')
                return True
            if payment.attempts.filter(status=PaymentAttempt.Status.AUTHORIZED).exists():
                self.stdout.write(
                    f'{order.code}: authorised but not captured, capture or void it at Razorpay',
                )
                return True
        if release_unpaid_order(order.pk):
            self.stdout.write(f'{order.code}: released')
        return True

    def _report_money_to_look_at(self):
        for payment in Payment.objects.refund_due().select_related('order'):
            self.stdout.write(
                f'{payment.order.code}: refund due, {from_paise(payment.owed_paise)} rupees',
            )
        for refund in PaymentRefund.objects.filter(
            status=PaymentRefund.Status.REQUESTED,
        ).select_related('attempt__payment__order'):
            self.stdout.write(
                f'{refund.attempt.payment.order.code}: refund {refund.idempotency_key} has no '
                'answer yet, send it again with the same key',
            )
