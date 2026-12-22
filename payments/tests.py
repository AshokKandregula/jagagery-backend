"""Tests for the core of the payment endpoints: amounts, ownership, one payment per order."""

from decimal import Decimal

from rest_framework import status

from accounts.models import AuthToken, Customer
from orders.models import Order

from .models import COD_HANDLING_FEE
from .testing import RazorpayTestCase


class PaymentTests(RazorpayTestCase):
    url = '/api/payments/'

    def setUp(self):
        super().setUp()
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
        payment_id = self.start(order).data['id']
        self.razorpay.pay('order_1')
        response = self.confirm(payment_id)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'PAID')
        self.assertIsNotNone(response.data['paid_at'])

    def test_cannot_pay_twice_for_same_order(self):
        order = self._make_order()
        payment_id = self.start(order).data['id']
        self.razorpay.pay('order_1')
        self.confirm(payment_id)
        second = self.start(order)
        self.assertEqual(second.data['id'], payment_id)
        self.assertEqual(second.data['status'], 'PAID')
        self.assertIsNone(second.data['checkout'])
        self.assertEqual(len(self.razorpay.orders), 1)

    def test_cannot_start_cash_on_delivery_twice_for_same_order(self):
        order = self._make_order(method=Order.PaymentMethod.COD)
        self.start(order)
        self.assertEqual(self.start(order).status_code, status.HTTP_400_BAD_REQUEST)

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
