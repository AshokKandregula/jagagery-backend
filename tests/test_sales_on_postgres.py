"""Sales added up by a real PostgreSQL database, which groups by day in its own way."""
import os

import django
import pytest
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


@pytest.mark.skipif('CI' not in os.environ, reason='needs a PostgreSQL user that can create databases')
def test_sales_add_up_on_postgres():
    django.setup()
    assert connection.vendor == 'postgresql'

    assert DiscoverRunner(interactive=False).run_tests(['staff.tests_sales']) == 0
