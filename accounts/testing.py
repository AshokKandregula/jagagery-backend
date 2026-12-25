"""Test helpers shared by the suites that sign a customer in with a real code."""

import re

from django.test import override_settings


def ask_for_code(test, phone: str) -> str:
    """Ask for a sign-in code and read it where a developer does: in the backend window."""
    with override_settings(DEBUG=True), test.assertLogs('accounts.sms', 'WARNING') as window:
        response = test.client.post('/api/auth/otp/request/', {'phone': phone}, format='json')
    test.assertEqual(response.status_code, 201, response.data)
    return re.search(r'\b[0-9]{6}\b', window.output[0]).group()
