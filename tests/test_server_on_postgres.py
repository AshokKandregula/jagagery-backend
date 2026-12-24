"""What a server needs from PostgreSQL: the payment check's lock, a backup and its restore.

`manage.py test` uses SQLite, which has neither.
"""
import os

import django
import pytest
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


# Never on a developer's PC: its database user cannot create a test database.
@pytest.mark.skipif('CI' not in os.environ, reason='needs a PostgreSQL user that can create databases')
def test_the_lock_and_the_backup_work_on_postgres():
    django.setup()
    assert connection.vendor == 'postgresql'

    failures = DiscoverRunner(interactive=False).run_tests([
        'payments.reconcile_lock_tests',
        'staff.backup_restore_tests',
    ])

    assert failures == 0
