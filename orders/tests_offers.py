"""Tests for public offers: coupons that staff chose to advertise on the storefront."""

from decimal import Decimal

from django.contrib.auth.models import User
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Coupon


class PublicOffersTests(APITestCase):
    """GET /api/offers/ — the storefront's list of advertised discount codes."""

    def test_lists_only_active_public_coupons(self):
        Coupon.objects.create(code='HARVEST10', percent_off=10,
                              min_subtotal=Decimal('499'), is_public=True)
        Coupon.objects.create(code='FRIENDS25', percent_off=25)                    # private
        Coupon.objects.create(code='OLDSALE', percent_off=5,
                              is_public=True, is_active=False)                     # switched off

        response = self.client.get('/api/offers/')   # no credentials: it is public

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([offer['code'] for offer in response.json()], ['HARVEST10'])

    def test_offer_shape(self):
        Coupon.objects.create(code='FLAT50', amount_off=Decimal('50'),
                              min_subtotal=Decimal('799'), is_public=True)

        offer = self.client.get('/api/offers/').json()[0]

        # Exactly these keys: no id and no flags leak to the public.
        self.assertEqual(offer, {
            'code': 'FLAT50',
            'percent_off': None,
            'amount_off': '50.00',
            'min_subtotal': '799.00',
        })

    def test_coupons_are_private_by_default(self):
        Coupon.objects.create(code='SECRET', percent_off=50)
        self.assertEqual(self.client.get('/api/offers/').json(), [])

    def test_offers_are_ordered_by_code(self):
        for code in ('ZEST', 'APPLE', 'MANGO'):
            Coupon.objects.create(code=code, percent_off=5, is_public=True)
        codes = [offer['code'] for offer in self.client.get('/api/offers/').json()]
        self.assertEqual(codes, ['APPLE', 'MANGO', 'ZEST'])

    def test_offers_are_read_only(self):
        response = self.client.post('/api/offers/', {'code': 'HACK'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_bad_token_does_not_block_offers(self):
        response = self.client.get('/api/offers/', HTTP_AUTHORIZATION='Token not-a-real-token')
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class StaffCouponPublicFlagTests(APITestCase):
    """Staff decide which coupons are advertised."""

    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        res = self.client.post('/api/staff/auth/login/',
                               {'username': 'mill', 'password': 'pw'}, format='json')
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')

    def test_new_coupon_is_private_unless_asked(self):
        res = self.client.post('/api/staff/coupons/',
                               {'code': 'HARVEST10', 'percent_off': 10}, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertIs(res.data['is_public'], False)

    def test_staff_can_publish_and_unpublish_a_coupon(self):
        coupon = Coupon.objects.create(code='HARVEST10', percent_off=10)

        res = self.client.patch(f'/api/staff/coupons/{coupon.id}/',
                                {'is_public': True}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIs(res.data['is_public'], True)

        self.client.credentials()   # the storefront has no token
        self.assertEqual(len(self.client.get('/api/offers/').json()), 1)
