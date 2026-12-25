"""Payments in the Django admin. Online money can be read here, never edited."""

from django.contrib import admin

from .models import Payment, PaymentAttempt, PaymentRefund, RazorpayEvent


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ['order', 'provider', 'status', 'amount', 'handling_fee', 'paid_at']
    list_filter = ['provider', 'status']
    search_fields = ['order__code', 'provider_ref']

    # Only a cash payment can be edited here, and only whether it was paid.
    readonly_fields = [
        'order', 'provider', 'amount', 'handling_fee', 'currency', 'razorpay_order_id',
        'provider_ref',
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        """Only Razorpay's proof marks an online payment paid, so nobody can edit one."""
        return not _is_online(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        """A customer may still pay the Razorpay order of a payment switched to cash."""
        has_razorpay_order = obj is not None and obj.razorpay_order_id is not None
        is_kept = _is_online(obj) or has_razorpay_order
        return not is_kept and super().has_delete_permission(request, obj)


def _is_online(payment):
    return payment is not None and payment.provider == Payment.Provider.RAZORPAY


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
