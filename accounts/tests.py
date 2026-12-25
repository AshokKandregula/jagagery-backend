"""Tests for sign-in with a code, DPDP consent and sessions (design 3d/3j).

The limits on codes are in tests_sign_in_codes.py.
"""

from rest_framework import status
from rest_framework.test import APITestCase

from .models import AuthToken, ConsentRecord, Customer
from .testing import ask_for_code


class OtpVerifyTests(APITestCase):
    verify_url = '/api/auth/otp/verify/'
    phone = '+919845022319'

    def _verify(self, code, **extra):
        return self.client.post(self.verify_url, {
            'phone': self.phone, 'code': code, 'consent_fulfilment': True, **extra,
        }, format='json')

    def test_verify_success_returns_token_and_creates_customer(self):
        response = self._verify(ask_for_code(self, self.phone))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        customer = Customer.objects.get(phone=self.phone)
        self.assertEqual(AuthToken.objects.get(customer=customer).key, response.data['token'])
        self.assertEqual(response.data['customer']['phone'], self.phone)

    def test_verify_records_both_consents(self):
        self._verify(ask_for_code(self, self.phone), consent_marketing=True)
        customer = Customer.objects.get(phone=self.phone)
        fulfilment = customer.consents.get(purpose=ConsentRecord.Purpose.FULFILMENT)
        marketing = customer.consents.get(purpose=ConsentRecord.Purpose.MARKETING)
        self.assertTrue(fulfilment.granted)
        self.assertTrue(marketing.granted)

    def test_marketing_defaults_to_declined_when_omitted(self):
        """DPDP: marketing is a SEPARATE opt-in, off unless explicitly chosen."""
        self._verify(ask_for_code(self, self.phone))
        customer = Customer.objects.get(phone=self.phone)
        marketing = customer.consents.get(purpose=ConsentRecord.Purpose.MARKETING)
        self.assertFalse(marketing.granted)

    def test_verify_requires_fulfilment_consent(self):
        response = self._verify(ask_for_code(self, self.phone), consent_fulfilment=False)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Customer.objects.filter(phone=self.phone).exists())

    def test_code_cannot_be_reused(self):
        code = ask_for_code(self, self.phone)
        self.assertEqual(self._verify(code).status_code, status.HTTP_200_OK)
        self.assertEqual(self._verify(code).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(AuthToken.objects.count(), 1)

    def test_a_returning_customer_keeps_their_record_however_the_number_is_typed(self):
        customer = Customer.objects.create(phone=self.phone, name='Ananya')
        response = self._verify(ask_for_code(self, '098450 22319'))
        self.assertEqual(response.data['customer']['id'], customer.id)
        self.assertEqual(Customer.objects.count(), 1)


class SignOutTests(APITestCase):
    url = '/api/auth/sign-out/'

    def setUp(self):
        self.customer = Customer.objects.create(phone='+919845022319')
        AuthToken.objects.create(key='a' * 40, customer=self.customer)
        AuthToken.objects.create(key='b' * 40, customer=self.customer)

    def _as(self, key):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {key}')

    def test_the_token_stops_working_and_other_devices_stay_signed_in(self):
        self._as('a' * 40)
        self.assertEqual(self.client.post(self.url).status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(
            self.client.get('/api/auth/me/').status_code, status.HTTP_401_UNAUTHORIZED,
        )
        self._as('b' * 40)
        self.assertEqual(self.client.get('/api/auth/me/').status_code, status.HTTP_200_OK)

    def test_signing_out_needs_a_session(self):
        self.assertEqual(self.client.post(self.url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(AuthToken.objects.count(), 2)


class MeEndpointTests(APITestCase):
    me_url = '/api/auth/me/'

    def setUp(self):
        self.customer = Customer.objects.create(phone='+919845022319', name='Ananya')
        self.token = AuthToken.objects.create(key='a' * 40, customer=self.customer)

    def test_me_requires_authentication(self):
        response = self.client.get(self.me_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_me_returns_current_customer_with_token(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')
        response = self.client.get(self.me_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['phone'], '+919845022319')
        self.assertEqual(response.data['name'], 'Ananya')

    def test_bad_token_is_rejected(self):
        self.client.credentials(HTTP_AUTHORIZATION='Token not-a-real-token')
        response = self.client.get(self.me_url)
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
