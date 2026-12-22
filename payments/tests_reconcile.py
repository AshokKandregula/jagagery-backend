"""The reconcile_payments command: find missed payments, release unpaid orders."""

from datetime import timedelta
from io import StringIO

from django.core.management import CommandError, call_command
from django.utils import timezone
from razorpay.errors import ServerError

from catalog.models import InventoryItem
from orders.models import Order

from .models import Payment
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
        self.assertIn(f'{self.order.code}: authorised', self.run_command())
        self.assertEqual(self.state(), ('PENDING', 8))

    def test_cash_on_delivery_and_paid_orders_are_left_alone(self):
        self.order = self.place_order(method='COD')
        self.start(self.order)
        self.run_command()
        self.assertEqual(self.state()[0], 'PENDING')

    def test_stock_returns_even_if_its_row_was_deleted(self):
        InventoryItem.objects.all().delete()
        self.let_time_pass(16)
        self.run_command()
        self.assertEqual(InventoryItem.objects.get().quantity, 2)

    def test_money_that_arrived_after_the_release_is_found_and_reported(self):
        self.start(self.order)
        self.let_time_pass(16)
        self.run_command()
        self.razorpay.pay('order_1')
        output = self.run_command()
        self.assertIn(f'{self.order.code}: refund due, 427.00 rupees', output)
        self.assertEqual(self.state(), ('CANCELLED', 10))
