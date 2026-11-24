"""Migration tests for upgrade-safe staff signup bootstrap state."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class StaffSignupGateMigrationTests(TransactionTestCase):
    migrate_from = ('staff', '0001_initial')
    migrate_to = ('staff', '0002_staffsignupgate')

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_from])
        old_apps = executor.loader.project_state([self.migrate_from]).apps
        User = old_apps.get_model('auth', 'User')
        User.objects.create(username='existing', password='!', is_staff=True)

        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_to])
        self.apps = executor.loader.project_state([self.migrate_to]).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_existing_staff_marks_bootstrap_claimed_during_upgrade(self):
        Gate = self.apps.get_model('staff', 'StaffSignupGate')

        self.assertIsNotNone(Gate.objects.get(pk=1).claimed_at)
