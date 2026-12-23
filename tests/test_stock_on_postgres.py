"""The staff stock suites, on a real PostgreSQL database.

`manage.py test` runs them on SQLite, which ignores row locks, so it cannot see a
lock that PostgreSQL refuses.
"""
import os

import django
import pytest
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


# Never on a developer's PC: its database user cannot create a test database.
@pytest.mark.skipif('CI' not in os.environ, reason='needs a PostgreSQL user that can create databases')
def test_staff_stock_edits_work_on_postgres():
    django.setup()
    assert connection.vendor == 'postgresql'

    failures = DiscoverRunner(interactive=False).run_tests(
        ['staff.tests_stock', 'staff.tests_inventory_allocation'],
    )

    assert failures == 0
