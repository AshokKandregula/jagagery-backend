"""The settings a public server runs with, read in a process of their own."""

import json
import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase, TestCase

SERVER = {
    'SECRET_KEY': 'only-for-this-test-7f3kq9x2mw8vz5ty4nb6cr1dj0hsgpaeu-LQZ',
    'DEBUG': 'False',
    'ALLOWED_HOSTS': 'shop.example.com, mill.example.com',
}
PRINT_SETTINGS = (
    'import json; from django.conf import settings; '
    "print(json.dumps({name: getattr(settings, name) for name in %r}, default=str))"
)


def run_python(arguments, environment):
    # Every name is given, so that a developer's .env cannot change the answer.
    blank = {name: '' for name in (
        'HTTPS_ONLY', 'TRUST_PROXY_HTTPS', 'HSTS_SECONDS', 'CSRF_TRUSTED_ORIGINS', 'ALERT_EMAILS',
        'EMAIL_HOST', 'EMAIL_PORT', 'EMAIL_USE_TLS', 'DB_SSLMODE', 'STATIC_ROOT',
    )}
    return subprocess.run(
        [sys.executable, *arguments], cwd=settings.BASE_DIR, capture_output=True, text=True,
        env={**os.environ, 'DJANGO_SETTINGS_MODULE': 'config.settings', **blank, **environment},
    )


def read_settings(names, **environment):
    done = run_python(['-c', PRINT_SETTINGS % (names,)], {**SERVER, **environment})
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


class ServerSettingsTests(SimpleTestCase):
    def test_the_deploy_check_reports_nothing(self):
        done = run_python(
            ['manage.py', 'check', '--deploy', '--fail-level', 'WARNING'], SERVER,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('no issues (0 silenced)', done.stdout)

    def test_a_server_answers_only_its_own_hosts_over_https(self):
        found = read_settings([
            'ALLOWED_HOSTS', 'SECURE_SSL_REDIRECT', 'SESSION_COOKIE_SECURE', 'CSRF_COOKIE_SECURE',
            'SECURE_HSTS_SECONDS', 'SECURE_PROXY_SSL_HEADER', 'OTP_ACCEPT_ANY_CODE',
        ])
        self.assertEqual(found, {
            'ALLOWED_HOSTS': ['shop.example.com', 'mill.example.com'],
            'SECURE_SSL_REDIRECT': True,
            'SESSION_COOKIE_SECURE': True,
            'CSRF_COOKIE_SECURE': True,
            'SECURE_HSTS_SECONDS': 3600,
            'SECURE_PROXY_SSL_HEADER': None,
            'OTP_ACCEPT_ANY_CODE': False,
        })

    def test_the_development_server_stays_on_http(self):
        found = read_settings(
            ['SECURE_SSL_REDIRECT', 'SESSION_COOKIE_SECURE', 'SECURE_HSTS_SECONDS'], DEBUG='True',
        )
        self.assertEqual(found, {
            'SECURE_SSL_REDIRECT': False, 'SESSION_COOKIE_SECURE': False, 'SECURE_HSTS_SECONDS': 0,
        })

    def test_the_proxy_is_believed_only_when_told_to(self):
        found = read_settings(['SECURE_PROXY_SSL_HEADER'], TRUST_PROXY_HTTPS='True')
        self.assertEqual(found['SECURE_PROXY_SSL_HEADER'], ['HTTP_X_FORWARDED_PROTO', 'https'])

    def test_a_setting_left_blank_means_its_default(self):
        found = read_settings(
            ['DATABASES', 'RAZORPAY_CURRENCY'], DB_HOST='', DB_PORT='', RAZORPAY_CURRENCY='',
        )
        database = found['DATABASES']['default']
        self.assertEqual(
            (database['HOST'], database['PORT'], found['RAZORPAY_CURRENCY']),
            ('localhost', '5432', 'INR'),
        )

    def test_the_database_connection_can_be_made_to_use_encryption(self):
        found = read_settings(['DATABASES'], DB_SSLMODE='require')
        self.assertEqual(found['DATABASES']['default']['OPTIONS']['sslmode'], 'require')

    def test_an_error_on_a_server_is_mailed_but_a_wrong_address_is_only_logged(self):
        script = (
            'import django, logging; django.setup(); '
            'from django.core import mail; mail.outbox = []; '
            'from django.conf import settings; '
            "settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'; "
            "logging.getLogger('django.request').error('broken'); "
            "logging.getLogger('django.security.DisallowedHost').error('stranger'); "
            'print([message.subject for message in mail.outbox])'
        )
        done = run_python(
            ['-c', script],
            {**SERVER, 'ALERT_EMAILS': 'founder@example.com', 'EMAIL_HOST': 'mail.example.com'},
        )
        self.assertEqual(done.stdout.strip(), "['[Shop server] broken']", done.stderr)
        self.assertIn('stranger', done.stderr)

    def test_alerts_without_a_mail_server_stop_the_start(self):
        done = run_python(
            ['manage.py', 'check'], {**SERVER, 'ALERT_EMAILS': 'founder@example.com'},
        )
        self.assertIn('ALERT_EMAILS needs EMAIL_HOST', done.stderr)

    def test_a_switch_that_is_neither_true_nor_false_stops_the_server(self):
        done = run_python(['manage.py', 'check'], {**SERVER, 'HTTPS_ONLY': 'yes'})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('HTTPS_ONLY must be True or False', done.stderr)


class HttpsRedirectTests(TestCase):
    def test_plain_http_is_sent_to_https_but_health_is_answered(self):
        with self.settings(SECURE_SSL_REDIRECT=True):
            page = self.client.get('/api/docs/')
            health = [
                self.client.get(f'/api/health/{name}').status_code
                for name in ('', 'ready/', 'jobs/')
            ]
        self.assertRedirects(
            page, 'https://testserver/api/docs/', status_code=301, fetch_redirect_response=False,
        )
        self.assertEqual(health, [200, 200, 503])   # no payment check has run in this test

    def test_no_other_website_is_allowed_to_call_the_api(self):
        response = self.client.get('/api/health/', HTTP_ORIGIN='https://elsewhere.example')
        self.assertNotIn('Access-Control-Allow-Origin', response)
