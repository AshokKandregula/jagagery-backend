"""The Indian day, on a real PostgreSQL database in CI.

`manage.py test` runs the same tests on SQLite, which works out the date of a stored
time in its own way. On a PC this file does only that: a pass there proves nothing
about PostgreSQL.
"""
import os
import subprocess
import sys
from pathlib import Path

import django
from django.db import connection
from django.test.runner import DiscoverRunner

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
os.environ.setdefault('SECRET_KEY', 'smoke-test-dummy-key-not-a-secret')

TESTS = 'config.tests_india_day'


def test_the_day_starts_at_midnight_in_india_on_postgres():
    if 'CI' not in os.environ:   # a developer's database user cannot create a test database
        root = Path(__file__).resolve().parent.parent
        subprocess.run([sys.executable, 'manage.py', 'test', TESTS], cwd=root, check=True)
        return

    django.setup()
    assert connection.vendor == 'postgresql'
    runner = DiscoverRunner(interactive=False)
    assert runner.build_suite([TESTS]).countTestCases() > 0

    assert runner.run_tests([TESTS]) == 0
