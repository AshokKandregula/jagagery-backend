"""A sign-in code from before codes were scrambled is kept, and signs nobody in."""

from datetime import timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient


class SignInCodeMigrationTests(TransactionTestCase):
    before = [('accounts', '0001_initial')]
    after = [('accounts', '0003_sign_in_code_limits')]

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        executor.loader.project_state(self.before).apps.get_model(
            'accounts', 'OtpCode',
        ).objects.create(
            phone='+919845022319', code='123456',
            expires_at=timezone.now() + timedelta(minutes=5),
        )

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_a_readable_code_from_before_no_longer_signs_in(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        codes = executor.loader.project_state(self.after).apps.get_model('accounts', 'OtpCode')
        self.assertEqual(codes.objects.get().wrong_tries, 0)

        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        response = APIClient().post('/api/auth/otp/verify/', {
            'phone': '+919845022319', 'code': '123456', 'consent_fulfilment': True,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('not right', response.data['detail'])
