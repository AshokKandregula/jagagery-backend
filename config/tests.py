"""Tests for project-level endpoints (those that belong to no single app)."""

from unittest.mock import patch

from django.core.management import call_command
from django.db import OperationalError
from rest_framework import status
from rest_framework.test import APITestCase


class HealthEndpointTests(APITestCase):
    """GET /api/health/ tells a load balancer or uptime monitor the API is up."""

    def test_health_is_public_and_reports_ok(self):
        # No credentials: a monitor has no account.
        response = self.client.get('/api/health/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {'status': 'ok'})

    def test_health_ignores_a_bad_token(self):
        # A stale or garbage Authorization header must not turn "up" into 401.
        response = self.client.get('/api/health/', HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_health_is_read_only(self):
        response = self.client.post('/api/health/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class ReadyEndpointTests(APITestCase):
    """GET /api/health/ready/ tells a host whether this server can reach its database."""

    def test_ready_while_the_database_answers(self):
        response = self.client.get('/api/health/ready/')
        self.assertEqual((response.status_code, response.json()), (200, {'status': 'ok'}))

    def test_not_ready_when_the_database_is_gone_but_still_alive(self):
        with patch('config.views.connection.cursor', side_effect=OperationalError('no route')):
            with self.assertLogs('config.views', 'WARNING'):
                response = self.client.get('/api/health/ready/')
            self.assertEqual(self.client.get('/api/health/').status_code, 200)
        self.assertEqual((response.status_code, response.json()), (503, {'status': 'failing'}))


class JobsEndpointTests(APITestCase):
    """GET /api/health/jobs/ tells an outside monitor whether the payment check still runs."""

    def test_failing_until_a_payment_check_has_finished(self):
        self.assertEqual(self.client.get('/api/health/jobs/').status_code, 503)
        call_command('reconcile_payments')
        response = self.client.get('/api/health/jobs/')
        self.assertEqual((response.status_code, response.json()), (200, {'status': 'ok'}))

    def test_failing_when_the_database_is_gone(self):
        with patch('config.views.is_reconcile_late', side_effect=OperationalError('no route')):
            with self.assertLogs('config.views', 'WARNING'):
                response = self.client.get('/api/health/jobs/')
        self.assertEqual(response.status_code, 503)
