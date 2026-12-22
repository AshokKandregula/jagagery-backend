"""Payments in the Django admin. Online money can be read here, never edited."""

from django.contrib import admin

from .models import Payment, PaymentAttempt, PaymentRefund, RazorpayEvent


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ['order', 'provider', 'status', 'amount', 'handling_fee', 'paid_at']
    list_filter = ['provider', 'status']
    search_fields = ['order__code', 'provider_ref']

    def has_change_permission(self, request, obj=None):
        """Only Razorpay's proof marks an online payment paid, so staff cannot edit one."""
        if obj is not None and obj.provider == Payment.Provider.RAZORPAY:
            return False
        return super().has_change_permission(request, obj)


class LedgerAdmin(admin.ModelAdmin):
    """Rows written by Razorpay's answers only."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaymentAttempt)
class PaymentAttemptAdmin(LedgerAdmin):
    list_display = ['razorpay_payment_id', 'payment', 'status', 'amount_paise', 'method']
    list_filter = ['status', 'method']
    search_fields = ['razorpay_payment_id', 'payment__order__code']


@admin.register(PaymentRefund)
class PaymentRefundAdmin(LedgerAdmin):
    list_display = ['razorpay_refund_id', 'attempt', 'status', 'amount_paise', 'requested_by']
    list_filter = ['status']
    search_fields = ['razorpay_refund_id', 'idempotency_key']


@admin.register(RazorpayEvent)
class RazorpayEventAdmin(LedgerAdmin):
    list_display = ['event_type', 'outcome', 'created_at']
    list_filter = ['outcome', 'event_type']
