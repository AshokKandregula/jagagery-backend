"""The Django admin must not let the frozen GST snapshot be edited (review finding B4)."""

from django.contrib import admin
from django.test import SimpleTestCase

from .admin import OrderItemInline
from .models import Order


class OrderAdminTaxSnapshotTests(SimpleTestCase):
    def test_line_tax_snapshot_is_read_only(self):
        for field in ('tax_rate', 'taxable_value', 'tax_amount'):
            self.assertIn(field, OrderItemInline.readonly_fields)

    def test_order_tax_is_read_only(self):
        self.assertIn('tax', admin.site._registry[Order].readonly_fields)

    def test_the_key_that_prevents_a_second_order_is_read_only(self):
        self.assertIn('request_key', admin.site._registry[Order].readonly_fields)
