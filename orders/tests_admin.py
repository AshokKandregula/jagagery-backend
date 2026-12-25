"""What the Django admin must not let anyone change on an order by hand."""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from accounts.models import Customer

from .admin import OrderItemInline
from .models import Order


class OrderAdminTaxSnapshotTests(SimpleTestCase):
    """The frozen GST snapshot (review finding B4)."""

    def test_line_tax_snapshot_is_read_only(self):
        for field in ('tax_rate', 'taxable_value', 'tax_amount'):
            self.assertIn(field, OrderItemInline.readonly_fields)

    def test_order_tax_is_read_only(self):
        self.assertIn('tax', admin.site._registry[Order].readonly_fields)

    def test_the_key_that_prevents_a_second_order_is_read_only(self):
        self.assertIn('request_key', admin.site._registry[Order].readonly_fields)

class OrderAdminStatusTests(TestCase):
    def test_saving_an_order_cannot_cancel_it(self):
        order = Order.objects.create(
            customer=Customer.objects.create(phone='+919000000001'),
            ship_name='Test', ship_phone='+910000000000', ship_line='1 St',
            ship_city='Anakapalli', ship_pincode='531001', ship_state='AP',
        )
        self.client.force_login(get_user_model().objects.create_superuser('boss', password='pw'))
        change = reverse('admin:orders_order_change', args=[order.pk])
        shown = self.client.get(change).context['adminform'].form.initial
        saved = self.client.post(change, {
            **{name: value for name, value in shown.items() if value is not None},
            'items-TOTAL_FORMS': 0, 'items-INITIAL_FORMS': 0,
            'ship_name': 'Corrected', 'status': 'CANCELLED',
        })
        self.assertEqual(saved.status_code, 302)
        order.refresh_from_db()
        self.assertEqual((order.ship_name, order.status), ('Corrected', Order.Status.PENDING))
