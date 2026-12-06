"""Smoke test: the project boots.

Loads settings, imports every installed app and the URL conf, and runs Django's
system checks. It touches no database, so it passes with or without Postgres.
"""
import os

import django
from django.core.checks import Error, run_checks

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
os.environ.setdefault('SECRET_KEY', 'smoke-test-dummy-key-not-a-secret')


def test_django_boots_and_system_checks_pass():
    django.setup()
    errors = [msg for msg in run_checks() if msg.level >= Error().level]
    assert errors == []
