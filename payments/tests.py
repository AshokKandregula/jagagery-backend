"""Tests for the mock payment layer (Razorpay + COD)."""

from decimal import Decimal

from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from orders.models import Order

from .models import COD_HANDLING_FEE


class PaymentTests(APITestCase):
    url = '/api/payments/'

    def setUp(self):
        self.customer = Customer.objects.create(phone='+919845022319')
        self.token = AuthToken.objects.create(key='p' * 40, customer=self.customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {self.token.key}')

    def _make_order(self, method=Order.PaymentMethod.UPI, total='409.00'):
        return Order.objects.create(
            customer=self.customer, payment_method=method,
            ship_name='A', ship_phone='0', ship_line='l', ship_city='c',
            ship_pincode='560062', ship_state='KA', total=Decimal(total),
        )

    def test_upi_payment_amount_equals_order_total(self):
        order = self._make_order(method=Order.PaymentMethod.UPI, total='409.00')
        response = self.client.post(self.url, {'order': order.id}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['provider'], 'RAZORPAY')
        self.assertEqual(Decimal(response.data['amount']), Decimal('409.00'))
        self.assertEqual(Decimal(response.data['handling_fee']), Decimal('0.00'))
        self.assertEqual(response.data['status'], 'PENDING')

    def test_cod_adds_handling_fee(self):
        order = self._make_order(method=Order.PaymentMethod.COD, total='409.00')
        response = self.client.post(self.url, {'order': order.id}, format='json')
        self.assertEqual(response.data['provider'], 'COD')
        self.assertEqual(Decimal(response.data['handling_fee']), COD_HANDLING_FEE)
        self.assertEqual(Decimal(response.data['amount']), Decimal('434.00'))

    def test_confirm_marks_paid(self):
        order = self._make_order()
        created = self.client.post(self.url, {'order': order.id}, format='json')
        payment_id = created.data['id']
        response = self.client.post(f'{self.url}{payment_id}/confirm/', format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'PAID')
        self.assertIsNotNone(response.data['paid_at'])

    def test_cannot_pay_twice_for_same_order(self):
        order = self._make_order()
        self.client.post(self.url, {'order': order.id}, format='json')
        second = self.client.post(self.url, {'order': order.id}, format='json')
        self.assertEqual(second.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_pay_for_someone_elses_order(self):
        other = Customer.objects.create(phone='+910000000000')
        other_order = Order.objects.create(
            customer=other, ship_name='X', ship_phone='0', ship_line='l',
            ship_city='c', ship_pincode='000000', ship_state='NA',
            total=Decimal('100.00'),
        )
        response = self.client.post(self.url, {'order': other_order.id}, format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_requires_authentication(self):
        self.client.credentials()
        order = self._make_order()
        response = self.client.post(self.url, {'order': order.id}, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
