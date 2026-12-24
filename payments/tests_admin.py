"""Nobody can mark an online payment paid, or send an unpaid order to the mill, by hand."""

from django.contrib.auth import get_user_model
from django.urls import reverse

from orders.models import Order

from .models import Payment
from .testing import RazorpayTestCase


class PaymentsInTheDjangoAdminTests(RazorpayTestCase):
    def setUp(self):
        super().setUp()
        self.online = self.place_order()
        self.start(self.online)
        self.cash = self.place_order(method='COD')
        self.start(self.cash)
        self.client.credentials()
        self.client.force_login(get_user_model().objects.create_superuser('boss', password='pw'))

    def test_an_online_payment_can_be_read_but_not_changed_deleted_or_made_up(self):
        payment = self.online.payment
        change = reverse('admin:payments_payment_change', args=[payment.pk])
        self.assertEqual(self.client.get(change).status_code, 200)
        self.assertEqual(self.client.post(change, {'status': 'PAID'}).status_code, 403)
        delete = reverse('admin:payments_payment_delete', args=[payment.pk])
        self.assertEqual(self.client.post(delete, {'post': 'yes'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:payments_payment_add')).status_code, 403)
        payment.refresh_from_db()
        self.assertEqual(payment.status, Payment.Status.PENDING)

    def test_cash_can_be_marked_paid_but_not_turned_into_an_online_payment(self):
        change = reverse('admin:payments_payment_change', args=[self.cash.payment.pk])
        self.client.post(change, {
            'status': 'PAID', 'provider': 'RAZORPAY', 'paid_at_0': '', 'paid_at_1': '',
        })
        payment = Payment.objects.get(order=self.cash)
        self.assertEqual((payment.status, payment.provider), ('PAID', 'COD'))

    def test_a_payment_switched_to_cash_stays_because_its_window_may_still_be_open(self):
        self.sign_in()
        self.client.post(f'/api/orders/{self.online.id}/cash-on-delivery/')
        self.client.credentials()
        delete = reverse('admin:payments_payment_delete', args=[self.online.payment.pk])
        self.assertEqual(self.client.post(delete, {'post': 'yes'}).status_code, 403)
        self.assertEqual(Payment.objects.get(order=self.online).provider, 'COD')

    def test_an_unpaid_orders_status_and_due_time_are_read_only(self):
        for order, is_locked in ((self.online, True), (self.cash, False)):
            page = self.client.get(reverse('admin:orders_order_change', args=[order.pk]))
            self.assertEqual('name="status"' not in page.content.decode(), is_locked)
            self.assertNotContains(page, 'name="payment_due_at')
            for field in ('payment_method', 'total'):
                self.assertEqual(f'name="{field}"' not in page.content.decode(), is_locked)
        self.assertEqual(Order.objects.count(), 2)
