"""Tests for the staff (mill-operator) API: sign-in and the orders queue.

Test-first discipline: these are written BEFORE the views exist, so they fail first
(RED), then we implement just enough to make them pass (GREEN).

Two rules we are proving above all else:
  1. Staff auth is SEPARATE from customer auth — a customer token must NOT open staff doors.
  2. The staff orders queue is UNSCOPED — a mill operator sees EVERY customer's orders
     (the exact opposite of the customer OrderViewSet, which is scoped to `request.user`).
"""

from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.db import IntegrityError
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from orders.models import Order
from staff.models import StaffSignupGate, StaffToken


def make_order(customer, status=Order.Status.PENDING):
    """Minimal order for a customer (ship_* fields are required at the model level)."""
    return Order.objects.create(
        customer=customer, status=status,
        ship_name='Test', ship_phone='+910000000000', ship_line='1 St',
        ship_city='Anakapalli', ship_pincode='531001', ship_state='AP',
        subtotal=Decimal('500'), total=Decimal('549'), shipping=Decimal('49'),
    )


class StaffSignupTests(APITestCase):
    """The public signup route may claim exactly one durable staff bootstrap."""

    def setUp(self):
        self.url = '/api/staff/auth/signup/'
        self.valid_data = {
            'first_name': 'Ashok',
            'email': 'ashok@example.com',
            'username': 'mill-lead',
            'password': 'Cane-River-2026!',
            'password_confirm': 'Cane-River-2026!',
        }

    def test_first_staff_signup_claims_gate_and_returns_hashed_account_and_token(self):
        res = self.client.post(self.url, self.valid_data, format='json')

        self.assertEqual(res.status_code, 201)
        user = User.objects.get(username='mill-lead')
        self.assertEqual(user.first_name, 'Ashok')
        self.assertEqual(user.email, 'ashok@example.com')
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertNotEqual(user.password, self.valid_data['password'])
        self.assertTrue(user.check_password(self.valid_data['password']))
        self.assertEqual(StaffToken.objects.get(key=res.data['token']).user, user)
        self.assertEqual(res.data['user']['username'], 'mill-lead')
        self.assertNotIn('password', res.data)
        self.assertNotIn('password', res.data['user'])
        self.assertIsNotNone(StaffSignupGate.objects.get(pk=1).claimed_at)

    def test_registration_stays_closed_after_existing_staff_is_deleted(self):
        existing = User.objects.create_user(
            username='existing', password='Strong-pass-2026!', is_staff=True,
        )
        first = self.client.post(self.url, self.valid_data, format='json')
        self.assertEqual(first.status_code, 403)
        self.assertEqual(first.data['detail'], 'Staff registration is closed.')
        self.assertIsNotNone(StaffSignupGate.objects.get(pk=1).claimed_at)

        existing.delete()
        second = self.client.post(self.url, self.valid_data, format='json')

        self.assertEqual(second.status_code, 403)
        self.assertFalse(User.objects.filter(username='mill-lead').exists())
        self.assertEqual(StaffToken.objects.count(), 0)

    def test_non_staff_user_does_not_close_registration(self):
        User.objects.create_user(username='shopper', password='Strong-pass-2026!')

        res = self.client.post(self.url, self.valid_data, format='json')

        self.assertEqual(res.status_code, 201)
        self.assertTrue(User.objects.get(username='mill-lead').is_staff)

    def test_database_claim_has_exactly_one_winner(self):
        self.assertTrue(StaffSignupGate.claim_once())
        self.assertFalse(StaffSignupGate.claim_once())

    def test_occupied_username_is_rejected_without_consuming_gate(self):
        User.objects.create_user(username='mill-lead', password='Strong-pass-2026!')

        res = self.client.post(self.url, self.valid_data, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertIn('username', res.data)
        self.assertEqual(User.objects.filter(is_staff=True).count(), 0)
        self.assertIsNone(StaffSignupGate.objects.get(pk=1).claimed_at)

    def test_mismatched_password_confirmation_is_rejected(self):
        data = {**self.valid_data, 'password_confirm': 'Something-else-2026!'}

        res = self.client.post(self.url, data, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertIn('password_confirm', res.data)
        self.assertEqual(User.objects.count(), 0)
        self.assertIsNone(StaffSignupGate.objects.get(pk=1).claimed_at)

    def test_weak_password_is_rejected_by_django_validators(self):
        data = {**self.valid_data, 'password': 'password', 'password_confirm': 'password'}

        res = self.client.post(self.url, data, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertIn('password', res.data)
        self.assertEqual(User.objects.count(), 0)
        self.assertIsNone(StaffSignupGate.objects.get(pk=1).claimed_at)

    def test_malformed_email_is_rejected(self):
        data = {**self.valid_data, 'email': 'not-an-email'}

        res = self.client.post(self.url, data, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertIn('email', res.data)
        self.assertEqual(User.objects.count(), 0)
        self.assertIsNone(StaffSignupGate.objects.get(pk=1).claimed_at)

    def test_missing_required_field_is_rejected_without_consuming_gate(self):
        data = {key: value for key, value in self.valid_data.items() if key != 'first_name'}

        res = self.client.post(self.url, data, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertIn('first_name', res.data)
        self.assertEqual(User.objects.count(), 0)
        self.assertEqual(StaffToken.objects.count(), 0)
        self.assertIsNone(StaffSignupGate.objects.get(pk=1).claimed_at)

    def test_overlong_password_is_rejected_without_consuming_gate(self):
        password = 'A1!' + ('x' * 126)
        data = {**self.valid_data, 'password': password, 'password_confirm': password}

        res = self.client.post(self.url, data, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertIn('password', res.data)
        self.assertEqual(User.objects.count(), 0)
        self.assertIsNone(StaffSignupGate.objects.get(pk=1).claimed_at)

    def test_token_integrity_failure_rolls_back_gate_and_user(self):
        with patch(
            'staff.views.StaffToken.objects.create',
            side_effect=IntegrityError('simulated token collision'),
        ):
            with self.assertRaises(IntegrityError):
                self.client.post(self.url, self.valid_data, format='json')

        self.assertFalse(User.objects.filter(username='mill-lead').exists())
        self.assertEqual(StaffToken.objects.count(), 0)
        self.assertIsNone(StaffSignupGate.objects.get(pk=1).claimed_at)


class StaffLoginTests(APITestCase):
    def setUp(self):
        self.url = '/api/staff/auth/login/'
        self.staff = User.objects.create_user(
            username='mill', password='harvest-pw', is_staff=True,
        )

    def test_valid_staff_login_returns_token(self):
        res = self.client.post(
            self.url, {'username': 'mill', 'password': 'harvest-pw'}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn('token', res.data)
        self.assertEqual(res.data['user']['username'], 'mill')

    def test_wrong_password_is_rejected(self):
        res = self.client.post(
            self.url, {'username': 'mill', 'password': 'nope'}, format='json',
        )
        self.assertEqual(res.status_code, 400)

    def test_non_staff_user_cannot_get_a_staff_token(self):
        # A valid login, but this user is NOT staff -> must be refused.
        User.objects.create_user(username='shopper', password='pw', is_staff=False)
        res = self.client.post(
            self.url, {'username': 'shopper', 'password': 'pw'}, format='json',
        )
        self.assertEqual(res.status_code, 403)

    def test_missing_fields_is_a_400(self):
        res = self.client.post(self.url, {'username': 'mill'}, format='json')
        self.assertEqual(res.status_code, 400)


class StaffMeTests(APITestCase):
    def setUp(self):
        self.staff = User.objects.create_user(
            username='mill', password='pw', is_staff=True,
        )

    def _token(self):
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'}, format='json',
        )
        return res.data['token']

    def test_me_requires_a_token(self):
        res = self.client.get('/api/staff/auth/me/')
        self.assertEqual(res.status_code, 401)

    def test_me_returns_the_signed_in_staff_user(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self._token()}')
        res = self.client.get('/api/staff/auth/me/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['username'], 'mill')
        self.assertTrue(res.data['is_staff'])


class StaffOrdersScopeTests(APITestCase):
    """The queue must show ALL customers' orders and reject non-staff callers."""

    def setUp(self):
        self.staff = User.objects.create_user(
            username='mill', password='pw', is_staff=True,
        )
        # Two different customers, one order each.
        self.c1 = Customer.objects.create(phone='+911111111111')
        self.c2 = Customer.objects.create(phone='+922222222222')
        make_order(self.c1)
        make_order(self.c2)

    def _staff_token(self):
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'}, format='json',
        )
        return res.data['token']

    def test_staff_sees_every_customers_orders(self):
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self._staff_token()}')
        res = self.client.get('/api/staff/orders/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data), 2)   # BOTH customers' orders, not scoped

    def test_anonymous_is_unauthorized(self):
        res = self.client.get('/api/staff/orders/')
        self.assertEqual(res.status_code, 401)

    def test_customer_token_is_forbidden(self):
        # A real customer token must NOT open the staff queue.
        token = AuthToken.objects.create(key='c' * 40, customer=self.c1)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        res = self.client.get('/api/staff/orders/')
        self.assertEqual(res.status_code, 403)


class StaffOrderStatusTests(APITestCase):
    """Advancing an order through the mill's pack -> ship -> deliver states."""

    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        self.customer = Customer.objects.create(phone='+911111111111')
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')

    def test_valid_forward_transition(self):
        order = make_order(self.customer, status=Order.Status.PENDING)
        res = self.client.patch(
            f'/api/staff/orders/{order.id}/',
            {'status': Order.Status.PACKED}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PACKED)

    def test_illegal_backward_transition_is_rejected(self):
        order = make_order(self.customer, status=Order.Status.DELIVERED)
        res = self.client.patch(
            f'/api/staff/orders/{order.id}/',
            {'status': Order.Status.PENDING}, format='json',
        )
        self.assertEqual(res.status_code, 400)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.DELIVERED)   # unchanged

    def test_unknown_status_value_is_rejected(self):
        order = make_order(self.customer)
        res = self.client.patch(
            f'/api/staff/orders/{order.id}/',
            {'status': 'TELEPORTED'}, format='json',
        )
        self.assertEqual(res.status_code, 400)

    def test_non_staff_cannot_update_status(self):
        order = make_order(self.customer)
        self.client.credentials()   # drop the staff token
        res = self.client.patch(
            f'/api/staff/orders/{order.id}/',
            {'status': Order.Status.PACKED}, format='json',
        )
        self.assertEqual(res.status_code, 401)
