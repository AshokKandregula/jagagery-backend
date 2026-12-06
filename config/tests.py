"""Tests for project-level endpoints (those that belong to no single app)."""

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
