"""Orders placed before a migration survive it."""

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


class RequestKeyMigrationTests(TransactionTestCase):
    before = [('orders', '0005_order_payment_due_at')]
    after = [('orders', '0006_order_request_key')]

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old_apps = executor.loader.project_state(self.before).apps
        customer = old_apps.get_model('accounts', 'Customer').objects.create(phone='+919000000009')
        for number in range(3):
            old_apps.get_model('orders', 'Order').objects.create(
                customer=customer, code=f'OLD-{number}',
            )

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_many_orders_of_one_customer_survive_without_a_key(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        order = executor.loader.project_state(self.after).apps.get_model('orders', 'Order')
        self.assertEqual(list(order.objects.values_list('request_key', flat=True)), ['', '', ''])
