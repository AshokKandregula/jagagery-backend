"""Tests for staff Discounts (Coupon) CRUD."""

from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from orders.models import Coupon


class StaffCouponTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')

    def test_create_coupon(self):
        res = self.client.post('/api/staff/coupons/', {
            'code': 'HARVEST10', 'percent_off': 10, 'min_subtotal': '499',
            'is_active': True,
        }, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertTrue(Coupon.objects.filter(code='HARVEST10').exists())

    def test_list_coupons(self):
        Coupon.objects.create(code='HARVEST10', percent_off=10)
        res = self.client.get('/api/staff/coupons/')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(res.data), 1)

    def test_deactivate_coupon(self):
        coupon = Coupon.objects.create(code='HARVEST10', percent_off=10, is_active=True)
        res = self.client.patch(
            f'/api/staff/coupons/{coupon.id}/', {'is_active': False}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        coupon.refresh_from_db()
        self.assertFalse(coupon.is_active)

    def test_delete_coupon(self):
        coupon = Coupon.objects.create(code='HARVEST10', amount_off=Decimal('50'))
        res = self.client.delete(f'/api/staff/coupons/{coupon.id}/')
        self.assertEqual(res.status_code, 204)
        self.assertFalse(Coupon.objects.filter(id=coupon.id).exists())

    def test_non_staff_forbidden(self):
        self.client.credentials()
        self.assertEqual(self.client.get('/api/staff/coupons/').status_code, 401)
