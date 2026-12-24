from django.contrib import admin

from .models import Address, Coupon, Order, OrderItem


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    # Prices and the GST snapshot are frozen at checkout; the admin shows them only.
    readonly_fields = [
        'variant', 'quantity', 'unit_price', 'line_total',
        'tax_rate', 'taxable_value', 'tax_amount',
    ]


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ['code', 'customer', 'status', 'payment_method', 'total', 'created_at']
    list_filter = ['status', 'payment_method']
    search_fields = ['code', 'customer__phone', 'ship_name']
    # GST is the sum of the lines' frozen tax; editing it here would break that.
    # Clearing the due time by hand would send an unpaid order to the mill.
    # The delivery time decides the day on which cash counts as a sale.
    readonly_fields = ['tax', 'payment_due_at', 'delivered_at']
    inlines = [OrderItemInline]
    # The customer may be paying exactly this amount, this way, right now.
    LOCKED_UNTIL_PAID = [
        'status', 'payment_method', 'subtotal', 'discount', 'shipping', 'total', 'coupon_code',
    ]

    def get_readonly_fields(self, request, obj=None):
        # Until it is paid, only a payment or reconcile_payments may move an order.
        unpaid = obj is not None and obj.payment_due_at is not None
        return [*self.readonly_fields, *self.LOCKED_UNTIL_PAID] if unpaid else self.readonly_fields


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = ['code', 'percent_off', 'amount_off', 'min_subtotal', 'is_active']
    list_filter = ['is_active']


@admin.register(Address)
class AddressAdmin(admin.ModelAdmin):
    list_display = ['name', 'customer', 'city', 'pincode', 'state']
    search_fields = ['name', 'city', 'pincode']
