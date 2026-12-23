"""The staff stock suites and the lock order tests, on a real PostgreSQL database.

`manage.py test` uses SQLite, which ignores row locks, so it cannot see a lock that
PostgreSQL refuses.
"""
import os

import django
import pytest
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


@pytest.mark.skipif('CI' not in os.environ, reason='needs a PostgreSQL user that can create databases')
def test_staff_stock_edits_work_on_postgres():
    django.setup()
    assert connection.vendor == 'postgresql'

    failures = DiscoverRunner(interactive=False).run_tests([
        'staff.tests_stock',
        'staff.tests_inventory_allocation',
        'tests.stock_lock_order.StockLockOrderTests',
    ])

    assert failures == 0
