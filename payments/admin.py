from django.contrib import admin

from .models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ['order', 'provider', 'status', 'amount', 'handling_fee', 'paid_at']
    list_filter = ['provider', 'status']
    search_fields = ['order__code', 'provider_ref']
