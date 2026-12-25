"""Tests for the public facts about the shop."""

from django.test import SimpleTestCase, override_settings


class SellerFactsTests(SimpleTestCase):
    @override_settings(
        PACKER_NAME='Test Packer', PACKER_ADDRESS='1 Test Road, Testpur 531001',
        CUSTOMER_CARE_PHONE='+910000000000', CUSTOMER_CARE_EMAIL='care@example.com',
        FSSAI_LICENCE='TEST-LICENCE',
    )
    def test_serves_the_facts_from_settings_without_sign_in(self):
        res = self.client.get('/api/seller/', headers={'Authorization': 'Token stale'})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {
            'packer_name': 'Test Packer', 'packer_address': '1 Test Road, Testpur 531001',
            'customer_care_phone': '+910000000000', 'customer_care_email': 'care@example.com',
            'fssai_licence': 'TEST-LICENCE',
        })

    def test_a_fact_that_is_not_set_is_empty(self):
        self.assertEqual(set(self.client.get('/api/seller/').json().values()), {''})
