"""Tests for the label facts staff enter for a product."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from catalog.models import OrganicCertificate, Product, ProductVariant
from catalog.organic import EXPIRED_MESSAGE, NOT_CERTIFIED_MESSAGE


class StaffProductLabelTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        res = self.client.post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')
        self.product = Product.objects.create(name='Organic Block')
        ProductVariant.objects.create(
            product=self.product, form=ProductVariant.Form.BLOCK, pack_size_grams=500,
            price='100.00', mrp='110.00',
        )
        self.url = f'/api/staff/products/{self.product.id}/label/'
        self.certificate = {
            'number': 'TEST-9', 'certifier': 'Test Certifier',
            'valid_until_on': (timezone.localdate() + timedelta(days=9)).isoformat(),
        }

    def test_staff_save_and_read_back_the_facts(self):
        body = {'country_of_origin': 'India', 'organic_certificate': self.certificate}

        res = self.client.put(self.url, body, format='json')

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {**body, 'problem': ''})
        self.assertEqual(self.client.get(self.url).json(), res.json())

    def test_saving_again_replaces_the_certificate(self):
        self.client.put(
            self.url, {'country_of_origin': '', 'organic_certificate': self.certificate},
            format='json',
        )
        newer = {**self.certificate, 'number': 'TEST-10'}

        self.client.put(
            self.url, {'country_of_origin': '', 'organic_certificate': newer}, format='json',
        )

        self.assertEqual(OrganicCertificate.objects.get().number, 'TEST-10')

    def test_null_removes_the_certificate_and_the_answer_names_the_problem(self):
        self.client.put(
            self.url, {'country_of_origin': '', 'organic_certificate': self.certificate},
            format='json',
        )

        res = self.client.put(
            self.url, {'country_of_origin': '', 'organic_certificate': None}, format='json',
        )

        self.assertEqual(res.json()['problem'], NOT_CERTIFIED_MESSAGE)
        self.assertFalse(OrganicCertificate.objects.exists())

    def test_an_expired_certificate_is_shown_to_staff_with_the_problem(self):
        expired = {**self.certificate, 'valid_until_on': '2020-01-01'}

        res = self.client.put(
            self.url, {'country_of_origin': '', 'organic_certificate': expired}, format='json',
        )

        self.assertEqual(res.json()['organic_certificate'], expired)
        self.assertEqual(res.json()['problem'], NOT_CERTIFIED_MESSAGE)

    def test_an_expired_certificate_is_named_even_when_nothing_says_organic(self):
        Product.objects.update(name='Plain Block')
        expired = {**self.certificate, 'valid_until_on': '2020-01-01'}

        res = self.client.put(
            self.url, {'country_of_origin': '', 'organic_certificate': expired}, format='json',
        )

        self.assertEqual(res.json()['problem'], EXPIRED_MESSAGE)

    def test_the_product_list_tells_staff_what_the_shop_hides(self):
        Product.objects.update(is_published=True)

        row = self.client.get('/api/staff/products/').json()[0]

        self.assertEqual((row['is_published'], row['is_in_shop']), (True, False))

    def test_an_incomplete_form_is_refused_and_nothing_is_stored(self):
        res = self.client.put(self.url, {
            'country_of_origin': 'India', 'organic_certificate': {'number': 'TEST-9'},
        }, format='json')

        self.assertEqual(res.status_code, 400)
        self.assertEqual(set(res.json()['organic_certificate']), {'certifier', 'valid_until_on'})
        self.product.refresh_from_db()
        self.assertEqual(self.product.country_of_origin, '')
        self.assertFalse(OrganicCertificate.objects.exists())
        for missing in ('country_of_origin', 'organic_certificate'):
            body = {'country_of_origin': '', 'organic_certificate': None}
            del body[missing]
            self.assertIn(missing, self.client.put(self.url, body, format='json').json())

    def test_publishing_is_refused_until_the_claim_is_certified(self):
        publish = f'/api/staff/products/{self.product.id}/publish/'

        refused = self.client.post(publish)
        self.client.put(
            self.url, {'country_of_origin': '', 'organic_certificate': self.certificate},
            format='json',
        )

        self.assertEqual(refused.status_code, 400)
        self.assertEqual(refused.json(), {'detail': NOT_CERTIFIED_MESSAGE})
        self.assertEqual(self.client.post(publish).status_code, 200)

    def test_only_staff_may_read_or_write(self):
        customer = Customer.objects.create(phone='+910000000001')
        AuthToken.objects.create(customer=customer, key='c' * 40)
        body = {'country_of_origin': 'India', 'organic_certificate': None}

        self.client.credentials(HTTP_AUTHORIZATION=f'Token {"c" * 40}')
        self.assertEqual(self.client.put(self.url, body, format='json').status_code, 403)
        self.client.credentials()
        self.assertEqual(self.client.put(self.url, body, format='json').status_code, 401)
        self.assertEqual(self.client.get(self.url).status_code, 401)

        self.product.refresh_from_db()
        self.assertEqual(self.product.country_of_origin, '')

    def test_an_unknown_product_is_not_found(self):
        self.assertEqual(self.client.get('/api/staff/products/999999/label/').status_code, 404)
