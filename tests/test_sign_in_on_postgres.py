"""The sign-in suites on a real PostgreSQL database.

`manage.py test` uses SQLite, which has no row locks, so requests at the same moment
(accounts/sign_in_lock_tests.py) can only be tested here.
"""
import os

import django
import pytest
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')


# Never on a developer's PC: its database user cannot create a test database.
@pytest.mark.skipif('CI' not in os.environ, reason='needs a PostgreSQL user that can create databases')
def test_sign_in_works_on_postgres():
    django.setup()
    assert connection.vendor == 'postgresql'

    failures = DiscoverRunner(interactive=False).run_tests([
        'accounts.tests',
        'accounts.tests_sign_in_codes',
        'accounts.tests_migrations',
        'accounts.sign_in_lock_tests',
    ])

    assert failures == 0
