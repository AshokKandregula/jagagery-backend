"""Orders placed before online payment existed keep their place in the mill's queue."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class PaymentDueMigrationTests(TransactionTestCase):
    before = [('orders', '0004_order_tax')]
    after = [('orders', '0005_order_payment_due_at')]

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old_apps = executor.loader.project_state(self.before).apps
        customer = old_apps.get_model('accounts', 'Customer').objects.create(phone='+919000000009')
        for number, status in enumerate(['PENDING', 'PACKED', 'SHIPPED', 'DELIVERED', 'CANCELLED']):
            old_apps.get_model('orders', 'Order').objects.create(
                customer=customer, code=f'OLD-{number}', status=status, payment_method='UPI',
            )

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_existing_orders_in_every_status_survive_and_are_not_awaiting_payment(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        order = executor.loader.project_state(self.after).apps.get_model('orders', 'Order')
        self.assertEqual(order.objects.count(), 5)
        self.assertFalse(order.objects.filter(payment_due_at__isnull=False).exists())
