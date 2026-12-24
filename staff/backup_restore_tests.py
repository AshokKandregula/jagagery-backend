"""Back up and restore a real database: run by tests/test_server_on_postgres.py only.

They need PostgreSQL and its tools, so the file is not named tests_*.py.
"""

from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TransactionTestCase

from catalog.models import Product


class BackupAndRestoreTests(TransactionTestCase):
    copy_name = 'jagagery_restore_test'

    def setUp(self):
        self.addCleanup(self.run_sql, f'DROP DATABASE IF EXISTS {self.copy_name}')
        self.run_sql(f'DROP DATABASE IF EXISTS {self.copy_name}')
        self.run_sql(f'CREATE DATABASE {self.copy_name}')

    def run_sql(self, statement):
        with connection.cursor() as cursor:
            cursor.execute(statement)

    def names_in_the_copy(self):
        copy = connection.copy()
        copy.settings_dict = {**connection.settings_dict, 'NAME': self.copy_name}
        try:
            with copy.cursor() as cursor:
                cursor.execute('SELECT name FROM catalog_product ORDER BY name')
                return [name for (name,) in cursor.fetchall()]
        finally:
            copy.close()

    def test_what_was_backed_up_comes_back_in_the_new_database_only(self):
        Product.objects.create(name='Jaggery Block')
        Product.objects.create(name='బెల్లం')
        with TemporaryDirectory() as folder:
            call_command('backup_database', to=folder, stdout=StringIO())
            [backup] = Path(folder).iterdir()
            Product.objects.all().delete()
            call_command('restore_database', str(backup), into=self.copy_name, stdout=StringIO())
            self.assertEqual(self.names_in_the_copy(), ['Jaggery Block', 'బెల్లం'])
            self.assertFalse(Product.objects.exists())
            with self.assertRaisesMessage(CommandError, 'not empty'):
                call_command('restore_database', str(backup), into=self.copy_name)
