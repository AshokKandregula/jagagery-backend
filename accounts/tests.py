"""Tests for the phone-OTP auth flow and DPDP consent (design 3d/3j)."""

from datetime import timedelta

from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import AuthToken, ConsentRecord, Customer, OtpCode


class OtpRequestTests(APITestCase):
    url = '/api/auth/otp/request/'

    def test_request_creates_a_code(self):
        """Asking for an OTP stores a 6-digit code for that phone."""
        response = self.client.post(self.url, {'phone': '+919845022319'})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        otp = OtpCode.objects.get(phone='+919845022319')
        self.assertEqual(len(otp.code), 6)
        self.assertFalse(otp.is_used)

    def test_request_without_phone_is_rejected(self):
        response = self.client.post(self.url, {})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


@override_settings(OTP_ACCEPT_ANY_CODE=False)   # real checking, whatever DEBUG is locally
class OtpVerifyTests(APITestCase):
    request_url = '/api/auth/otp/request/'
    verify_url = '/api/auth/otp/verify/'
    phone = '+919845022319'

    def _get_code(self):
        """Helper: request an OTP and read the code straight from the DB."""
        self.client.post(self.request_url, {'phone': self.phone})
        return OtpCode.objects.filter(phone=self.phone).first().code

    def test_verify_success_returns_token_and_creates_customer(self):
        code = self._get_code()
        response = self.client.post(self.verify_url, {
            'phone': self.phone, 'code': code, 'consent_fulfilment': True,
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('token', response.data)
        # A customer now exists, and the token belongs to them.
        customer = Customer.objects.get(phone=self.phone)
        self.assertTrue(AuthToken.objects.filter(customer=customer).exists())

    def test_verify_records_both_consents(self):
        """Fulfilment consent granted; marketing recorded per the flag (here: True)."""
        code = self._get_code()
        self.client.post(self.verify_url, {
            'phone': self.phone, 'code': code,
            'consent_fulfilment': True, 'consent_marketing': True,
        })
        customer = Customer.objects.get(phone=self.phone)
        fulfilment = customer.consents.get(purpose=ConsentRecord.Purpose.FULFILMENT)
        marketing = customer.consents.get(purpose=ConsentRecord.Purpose.MARKETING)
        self.assertTrue(fulfilment.granted)
        self.assertTrue(marketing.granted)

    def test_marketing_defaults_to_declined_when_omitted(self):
        """DPDP: marketing is a SEPARATE opt-in — off unless explicitly chosen."""
        code = self._get_code()
        self.client.post(self.verify_url, {
            'phone': self.phone, 'code': code, 'consent_fulfilment': True,
        })
        customer = Customer.objects.get(phone=self.phone)
        marketing = customer.consents.get(purpose=ConsentRecord.Purpose.MARKETING)
        self.assertFalse(marketing.granted)

    def test_verify_requires_fulfilment_consent(self):
        code = self._get_code()
        response = self.client.post(self.verify_url, {
            'phone': self.phone, 'code': code, 'consent_fulfilment': False,
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Customer.objects.filter(phone=self.phone).exists())

    def test_wrong_code_is_rejected(self):
        self._get_code()
        response = self.client.post(self.verify_url, {
            'phone': self.phone, 'code': '000000', 'consent_fulfilment': True,
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_expired_code_is_rejected(self):
        # Create a code that already expired one minute ago.
        OtpCode.objects.create(
            phone=self.phone, code='123456',
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        response = self.client.post(self.verify_url, {
            'phone': self.phone, 'code': '123456', 'consent_fulfilment': True,
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_code_cannot_be_reused(self):
        code = self._get_code()
        payload = {'phone': self.phone, 'code': code, 'consent_fulfilment': True}
        first = self.client.post(self.verify_url, payload)
        second = self.client.post(self.verify_url, payload)   # same code again
        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)


@override_settings(OTP_ACCEPT_ANY_CODE=True)
class OtpAnyCodeDevModeTests(APITestCase):
    """Temporary development mode: no SMS is sent yet, so any six-digit code signs in."""

    request_url = '/api/auth/otp/request/'
    verify_url = '/api/auth/otp/verify/'
    phone = '+919845022319'

    def _verify(self, code, **extra):
        return self.client.post(self.verify_url, {
            'phone': self.phone, 'code': code, 'consent_fulfilment': True, **extra,
        })

    def test_any_six_digit_code_signs_in(self):
        self.client.post(self.request_url, {'phone': self.phone})
        response = self._verify('111111')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('token', response.data)
        self.assertTrue(Customer.objects.filter(phone=self.phone).exists())

    def test_signs_in_even_when_no_code_was_requested(self):
        self.assertEqual(self._verify('000000').status_code, status.HTTP_200_OK)

    def test_outstanding_codes_are_burned(self):
        self.client.post(self.request_url, {'phone': self.phone})
        self._verify('111111')
        self.assertFalse(OtpCode.objects.filter(phone=self.phone, is_used=False).exists())

    def test_codes_that_are_not_six_digits_are_still_rejected(self):
        for code in ['12345', 'abcdef', '12 456', '']:
            with self.subTest(code=code):
                self.assertEqual(self._verify(code).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Customer.objects.filter(phone=self.phone).exists())

    def test_fulfilment_consent_is_still_required(self):
        response = self.client.post(self.verify_url, {
            'phone': self.phone, 'code': '111111', 'consent_fulfilment': False,
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class OtpAnyCodeIsOffByDefaultTests(APITestCase):
    """With the shortcut off, a made-up code does not sign in."""

    @override_settings(OTP_ACCEPT_ANY_CODE=False)
    def test_a_made_up_code_is_rejected_when_off(self):
        response = self.client.post('/api/auth/otp/verify/', {
            'phone': '+919845022319', 'code': '111111', 'consent_fulfilment': True,
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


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
