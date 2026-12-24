"""Sales and customers from a real PostgreSQL database, which groups and sorts in its own way."""
import os

import django
import pytest
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


@pytest.mark.skipif('CI' not in os.environ, reason='needs a PostgreSQL user that can create databases')
def test_sales_and_customers_add_up_on_postgres():
    django.setup()
    assert connection.vendor == 'postgresql'

    failures = DiscoverRunner(interactive=False).run_tests([
        'staff.tests_sales', 'staff.tests_customers',
    ])

    assert failures == 0
