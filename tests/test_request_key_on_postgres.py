"""Placing the same order twice, on a real PostgreSQL database.

`manage.py test` uses SQLite, which has no row locks, so two requests at the same moment
(orders/request_key_lock_tests.py) can only be tested here.
"""
import os

import django
import pytest
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


# Never on a developer's PC: its database user cannot create a test database.
@pytest.mark.skipif('CI' not in os.environ, reason='needs a PostgreSQL user that can create databases')
def test_one_order_per_key_on_postgres():
    django.setup()
    assert connection.vendor == 'postgresql'

    failures = DiscoverRunner(interactive=False).run_tests([
        'orders.tests_request_key',
        'orders.request_key_lock_tests',
    ])

    assert failures == 0
