"""Sign-in codes: who may ask, how often, how many tries, and what is kept (feature 009)."""

from datetime import timedelta

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .client_address import client_address
from .models import AuthToken, Customer, OtpCode
from .phone import normalise_indian_mobile
from .testing import ask_for_code

REQUEST = '/api/auth/otp/request/'
VERIFY = '/api/auth/otp/verify/'
PHONE = '+919845022319'


def wrong(code: str) -> str:
    """A six-digit code that is not this one."""
    return '000000' if code != '000000' else '111111'


class IndianMobileTests(SimpleTestCase):
    def test_every_usual_way_of_writing_a_number_gives_one_form(self):
        for raw in ['9845022319', '09845022319', '919845022319', '+919845022319',
                    ' +91 98450-22319 ', '98450 22319']:
            with self.subTest(raw=raw):
                self.assertEqual(normalise_indian_mobile(raw), PHONE)

    def test_anything_else_is_refused(self):
        for raw in ['', '984502231', '98450223199', '5845022319', '+449845022319', 'abcdefghij',
                    '+91+919845022319', '९८४५०२२३१९', '9845022319x']:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                normalise_indian_mobile(raw)


class ClientAddressTests(SimpleTestCase):
    def _address(self, **meta):
        return client_address(RequestFactory().get('/', **meta))

    def test_a_forwarded_address_is_ignored_unless_a_proxy_is_trusted(self):
        self.assertEqual(
            self._address(REMOTE_ADDR='203.0.113.7', HTTP_X_FORWARDED_FOR='198.51.100.1'),
            '203.0.113.7',
        )

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_behind_one_proxy_the_address_it_added_counts_not_a_made_up_one(self):
        self.assertEqual(
            self._address(REMOTE_ADDR='10.0.0.1', HTTP_X_FORWARDED_FOR='1.1.1.1, 198.51.100.1'),
            '198.51.100.1',
        )

    @override_settings(TRUSTED_PROXY_COUNT=2)
    def test_behind_two_proxies_the_first_of_them_wrote_the_address(self):
        self.assertEqual(
            self._address(
                REMOTE_ADDR='10.0.0.1', HTTP_X_FORWARDED_FOR='1.1.1.1, 198.51.100.1, 10.0.0.2',
            ),
            '198.51.100.1',
        )

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_a_request_that_did_not_pass_the_proxy_counts_as_itself(self):
        self.assertEqual(self._address(REMOTE_ADDR='203.0.113.7'), '203.0.113.7')

    @override_settings(TRUSTED_PROXY_COUNT=1)
    def test_a_caller_cannot_hide_behind_an_empty_first_entry(self):
        self.assertEqual(
            self._address(REMOTE_ADDR='10.0.0.1', HTTP_X_FORWARDED_FOR=', 198.51.100.1'),
            '198.51.100.1',
        )

    def test_ipv4_callers_stay_apart_on_a_server_that_listens_on_ipv6(self):
        self.assertEqual(self._address(REMOTE_ADDR='::ffff:203.0.113.7'), '203.0.113.7')

    def test_one_home_network_is_one_address_on_ipv6(self):
        self.assertEqual(
            self._address(REMOTE_ADDR='2001:db8:1:2::5'),
            self._address(REMOTE_ADDR='2001:db8:1:2:ffff::9'),
        )
        self.assertNotEqual(
            self._address(REMOTE_ADDR='2001:db8:1:2::5'),
            self._address(REMOTE_ADDR='2001:db8:1:3::5'),
        )


class AskForACodeTests(APITestCase):
    def _ask(self, phone=PHONE, **extra):
        with override_settings(DEBUG=True):
            return self.client.post(REQUEST, {'phone': phone}, format='json', **extra)

    def _age(self, **age):
        """Make every code asked for so far this much older."""
        for otp in OtpCode.objects.all():
            OtpCode.objects.filter(pk=otp.pk).update(created_at=otp.created_at - timedelta(**age))

    def test_the_answer_says_how_long_the_code_lives_and_when_to_ask_again(self):
        response = self._ask()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(
            response.json(), {'detail': 'OTP sent.', 'expires_in': 300, 'resend_in': 30},
        )

    def test_neither_the_code_nor_the_address_can_be_read_in_the_database(self):
        code = ask_for_code(self, PHONE)
        row = OtpCode.objects.values().get()
        self.assertEqual(len(row['code_hash']), 64)
        self.assertNotIn(code, row['code_hash'])
        self.assertNotIn('127.0.0.1', str(row))

    def test_the_window_shows_only_the_end_of_the_phone_number(self):
        with override_settings(DEBUG=True), self.assertLogs(level='DEBUG') as window:
            self.client.post(REQUEST, {'phone': PHONE}, format='json')
        text = '\n'.join(window.output)
        self.assertIn('2319', text)
        self.assertNotIn('9845022319', text)

    def test_without_development_mode_or_a_provider_asking_fails_and_leaves_no_trace(self):
        with self.assertNoLogs('accounts', level='DEBUG'):
            response = self.client.post(REQUEST, {'phone': PHONE}, format='json')
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(
            response.data['detail'],
            'We cannot send sign-in codes right now. Please try again later.',
        )
        self.assertFalse(OtpCode.objects.exists())

    def test_a_number_that_is_not_an_indian_mobile_is_refused(self):
        for phone in ['12345', '+449845022319', '']:
            with self.subTest(phone=phone):
                response = self._ask(phone)
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn('phone', response.data)
        self.assertEqual(self.client.post(REQUEST, {}, format='json').status_code, 400)
        self.assertFalse(OtpCode.objects.exists())

    def test_another_code_has_to_wait_thirty_seconds(self):
        self._ask()
        self._age(seconds=20)
        response = self._ask('09845022319')
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(response.data['retry_after'], 10)
        self.assertEqual(OtpCode.objects.count(), 1)

        self._age(seconds=10)
        self.assertEqual(self._ask().status_code, status.HTTP_201_CREATED)

    def test_a_sixth_code_in_an_hour_is_refused_until_the_first_is_an_hour_old(self):
        for _ in range(5):
            self.assertEqual(self._ask().status_code, status.HTTP_201_CREATED)
            self._age(minutes=5)
        response = self._ask()
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertAlmostEqual(response.data['retry_after'], 35 * 60, delta=2)
        self.assertIn('Too many codes for this number', response.data['detail'])

        self._age(minutes=35)
        self.assertEqual(self._ask().status_code, status.HTTP_201_CREATED)

    def test_one_internet_address_gets_thirty_codes_an_hour_for_any_phones(self):
        for number in range(30):
            response = self._ask(f'98450{number:05d}')
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self._age(minutes=50)

        with self.assertLogs('accounts.sign_in_codes', 'WARNING'):
            response = self._ask()
        self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertAlmostEqual(response.data['retry_after'], 10 * 60, delta=2)
        self.assertIn('your connection', response.data['detail'])

        elsewhere = self._ask(REMOTE_ADDR='203.0.113.7')
        self.assertEqual(elsewhere.status_code, status.HTTP_201_CREATED)

    def test_codes_that_no_limit_counts_any_more_are_removed(self):
        self._ask('9845000001')
        self._age(minutes=61)
        self._ask()
        self.assertEqual([otp.phone for otp in OtpCode.objects.all()], [PHONE])


class TryACodeTests(APITestCase):
    def _try(self, code, phone=PHONE):
        return self.client.post(
            VERIFY, {'phone': phone, 'code': code, 'consent_fulfilment': True}, format='json',
        )

    def assertRefused(self, response, words):
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['detail'], words)
        self.assertFalse(AuthToken.objects.exists())
        self.assertFalse(Customer.objects.exists())

    def test_in_development_only_the_code_in_the_window_signs_in(self):
        code = ask_for_code(self, PHONE)
        with override_settings(DEBUG=True):
            self.assertRefused(
                self._try(wrong(code)), 'That code is not right. You have 4 tries left.',
            )
            self.assertEqual(self._try(code).status_code, status.HTTP_200_OK)

    def test_after_five_wrong_tries_the_right_code_is_refused_too(self):
        code = ask_for_code(self, PHONE)
        for left in ['4 tries', '3 tries', '2 tries', '1 try']:
            self.assertRefused(
                self._try(wrong(code)), f'That code is not right. You have {left} left.',
            )
        too_many = 'Too many wrong tries. Ask for a new code.'
        self.assertRefused(self._try(wrong(code)), too_many)
        self.assertRefused(self._try(code), too_many)

    def test_the_right_code_still_works_on_the_fifth_try(self):
        code = ask_for_code(self, PHONE)
        for _ in range(4):
            self._try(wrong(code))
        self.assertEqual(self._try(code).status_code, status.HTTP_200_OK)

    def test_an_old_code_stops_working_when_a_new_one_is_sent(self):
        old = ask_for_code(self, PHONE)
        OtpCode.objects.update(created_at=timezone.now() - timedelta(seconds=31))
        new = ask_for_code(self, PHONE)
        if old != new:   # one time in a million they are the same
            self.assertEqual(self._try(old).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self._try(new).status_code, status.HTTP_200_OK)
        self.assertEqual(self._try(old).status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_code_cannot_be_checked_without_the_secret_key(self):
        code = ask_for_code(self, PHONE)
        with override_settings(SECRET_KEY='another-key-than-the-server-has'):
            self.assertRefused(
                self._try(code), 'That code is not right. You have 4 tries left.',
            )

    def test_an_expired_code_is_refused(self):
        code = ask_for_code(self, PHONE)
        OtpCode.objects.update(expires_at=timezone.now())
        self.assertRefused(self._try(code), 'This code has expired. Ask for a new one.')

    def test_a_code_is_refused_when_none_was_asked_for(self):
        self.assertRefused(self._try('123456'), 'This code has expired. Ask for a new one.')

    def test_a_code_belongs_to_one_phone(self):
        code = ask_for_code(self, PHONE)
        self.assertRefused(
            self._try(code, '+919845022318'), 'This code has expired. Ask for a new one.',
        )

    def test_a_bad_number_is_named_as_the_problem(self):
        response = self._try('123456', '12345')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('phone', response.data)
