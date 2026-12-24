"""The reconcile_payments command: find missed payments, release unpaid orders."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import CommandError, call_command
from django.utils import timezone
from razorpay.errors import ServerError

from catalog.models import InventoryItem
from orders.models import Order

from .attention import payments_needing_attention
from .gateway import GatewayUnavailable
from .models import Payment, PaymentRefund
from .refunds import refund_order
from .testing import RazorpayTestCase


class ReconcilePaymentsTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        self.order = self.place_order()

    def run_command(self):
        out = StringIO()
        call_command('reconcile_payments', stdout=out)
        return out.getvalue()

    def let_time_pass(self, minutes):
        """Move the due time back by this many minutes past due."""
        Order.objects.filter(pk=self.order.pk).update(
            payment_due_at=timezone.now() - timedelta(minutes=minutes),
        )

    def state(self):
        self.order.refresh_from_db()
        self.stock.refresh_from_db()
        return self.order.status, self.stock.quantity

    def test_an_order_nobody_paid_is_cancelled_and_its_stock_returns_once(self):
        self.start(self.order)
        self.assertEqual(self.state(), ('PENDING', 8))
        self.let_time_pass(16)
        self.assertIn(f'{self.order.code}: released', self.run_command())
        self.assertEqual(self.state(), ('CANCELLED', 10))
        self.assertIsNone(self.order.payment_due_at)
        self.assertEqual(Payment.objects.get().status, 'FAILED')
        self.run_command()
        self.assertEqual(self.state(), ('CANCELLED', 10))

    def test_an_order_whose_payment_was_never_started_is_released_too(self):
        self.let_time_pass(16)
        self.run_command()
        self.assertEqual(self.state(), ('CANCELLED', 10))

    def test_an_order_is_kept_through_the_grace_time(self):
        self.let_time_pass(14)
        self.run_command()
        self.assertEqual(self.state(), ('PENDING', 8))

    def test_a_payment_we_never_heard_about_pays_the_order_instead(self):
        self.start(self.order)
        self.razorpay.pay('order_1')
        self.let_time_pass(60)
        self.assertIn(f'{self.order.code}: paid', self.run_command())
        self.assertEqual(self.state(), ('PENDING', 8))
        self.assertIsNone(self.order.payment_due_at)

    def test_nothing_is_released_while_razorpay_cannot_be_asked(self):
        self.start(self.order)
        self.let_time_pass(60)
        self.razorpay.error = ServerError('down')
        with self.assertRaises(CommandError):
            self.run_command()
        self.assertEqual(self.state(), ('PENDING', 8))

    def test_an_authorised_payment_keeps_the_order_and_is_reported(self):
        self.start(self.order)
        self.razorpay.pay('order_1', status='authorized', captured=False)
        self.let_time_pass(60)
        output = self.run_command()
        self.assertIn(f'{self.order.code} has a payment that was authorised', output)
        self.assertNotIn('is unpaid', output)
        self.assertEqual(self.state(), ('PENDING', 8))

    def test_an_order_from_before_this_feature_is_followed_once_its_payment_was_started(self):
        Order.objects.update(payment_due_at=None, created_at=timezone.now() - timedelta(days=30))
        self.start(self.order)
        self.razorpay.pay('order_1')
        self.assertIn(f'{self.order.code}: paid', self.run_command())

    def test_one_order_that_cannot_be_checked_does_not_stop_the_others(self):
        self.start(self.order)
        other = self.place_order()
        Order.objects.update(payment_due_at=timezone.now() - timedelta(hours=2))
        self.razorpay.error = ServerError('down')
        with self.assertRaisesMessage(CommandError, f'asked about: {self.order.code}.'):
            self.run_command()
        other.refresh_from_db()
        self.assertEqual(other.status, 'CANCELLED')

    def test_an_unpaid_order_nobody_releases_is_reported(self):
        self.start(self.order)
        self.let_time_pass(61)
        self.assertEqual(
            [problem for _, problem in payments_needing_attention()],
            ['is unpaid, past its time and still holds stock: reconcile_payments is not '
             'running, or its log says why it cannot'],
        )

    def test_cash_on_delivery_and_paid_orders_are_left_alone(self):
        self.order.delete()
        cash = self.place_order(method='COD')
        self.start(cash)
        paid = self.place_paid_order()
        Order.objects.update(created_at=timezone.now() - timedelta(hours=5))
        self.stock.refresh_from_db()
        before = self.stock.quantity
        self.assertEqual(self.run_command(), '')
        for order in (cash, paid):
            order.refresh_from_db()
            self.assertEqual(order.status, 'PENDING')
        self.stock.refresh_from_db()
        self.assertEqual(self.stock.quantity, before)

    def test_stock_returns_even_if_its_row_was_deleted(self):
        InventoryItem.objects.all().delete()
        self.let_time_pass(16)
        self.run_command()
        self.assertEqual(InventoryItem.objects.get().quantity, 2)

    def test_money_that_arrived_after_the_release_is_found_and_refunded_once(self):
        self.start(self.order)
        self.let_time_pass(16)
        self.run_command()
        self.razorpay.pay('order_1')
        for _ in range(2):
            self.assertNotIn('needs a refund', self.run_command())
            [refund] = self.razorpay.refunds.values()
            self.assertEqual((refund['payment_id'], refund['amount']), ('pay_1', 42700))
        self.assertEqual(self.state(), ('CANCELLED', 10))

    def test_refunds_are_followed_without_a_webhook(self):
        paid = self.place_paid_order()
        refund_order(paid, key='refund-key-1', amount=None, reason='', requested_by=None)
        self.razorpay.finish_refund('refund-key-1')
        self.run_command()
        self.assertEqual(PaymentRefund.objects.get().status, 'PROCESSED')

    def test_a_refund_made_at_razorpay_is_found_without_a_webhook(self):
        self.start(self.order)
        self.razorpay.pay('order_1')
        self.razorpay.refunds['x'] = {
            'id': 'rfnd_1', 'payment_id': 'pay_1', 'amount': 42700, 'status': 'pending',
        }
        self.razorpay.finish_refund('x')
        self.assertNotIn('needs a refund', self.run_command())
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.payment_due_at)
        self.assertEqual(PaymentRefund.objects.get().amount_paise, 42700)

    def test_a_second_payment_just_after_the_first_is_found_without_a_webhook(self):
        paid = self.place_paid_order()
        self.assertNotIn(paid.code, self.run_command())
        self.razorpay.pay('order_1', 'pay_2')
        self.assertIn(f'{paid.code} needs a refund of ₹427.00', self.run_command())

    def test_a_refund_razorpay_never_made_is_closed_after_a_day(self):
        paid = self.place_paid_order()
        self.razorpay.error = ServerError('timeout')
        with self.assertRaises(GatewayUnavailable):
            refund_order(paid, key='refund-key-1', amount=None, reason='', requested_by=None)
        with self.assertRaisesMessage(CommandError, paid.code):
            self.run_command()
        self.razorpay.error = None
        self.run_command()
        self.assertEqual(PaymentRefund.objects.get().status, 'REQUESTED')
        PaymentRefund.objects.update(created_at=timezone.now() - timedelta(hours=25))
        self.assertIn('had a refund fail: ₹427.00', self.run_command())
        self.assertEqual(PaymentRefund.objects.get().status, 'FAILED')

    def test_a_failed_refund_already_repaid_at_razorpay_is_not_reported_as_owed(self):
        paid = self.place_paid_order()
        refund_order(
            paid, key='refund-key-1', amount=Decimal('100.00'), reason='', requested_by=None,
        )
        self.razorpay.finish_refund('refund-key-1', 'failed')
        self.razorpay.payment.refund(
            'pay_1', data={'amount': 10000}, headers={'X-Refund-Idempotency': 'by-hand'},
        )
        self.assertEqual(self.run_command(), '')
        self.assertEqual(PaymentRefund.objects.count(), 2)
