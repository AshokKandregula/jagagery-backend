from django.contrib import admin

from .models import Address, Coupon, Order, OrderItem


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ['variant', 'quantity', 'unit_price', 'line_total']


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ['code', 'customer', 'status', 'payment_method', 'total', 'created_at']
    list_filter = ['status', 'payment_method']
    search_fields = ['code', 'customer__phone', 'ship_name']
    inlines = [OrderItemInline]


@admin.register(Coupon)
class CouponAdmin(admin.ModelAdmin):
    list_display = ['code', 'percent_off', 'amount_off', 'min_subtotal', 'is_active']
    list_filter = ['is_active']


@admin.register(Address)
class AddressAdmin(admin.ModelAdmin):
    list_display = ['name', 'customer', 'city', 'pincode', 'state']
    search_fields = ['name', 'city', 'pincode']
