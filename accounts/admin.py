from django.contrib import admin

from .models import ConsentRecord, Customer


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ['phone', 'name', 'created_at']
    search_fields = ['phone', 'name']


@admin.register(ConsentRecord)
class ConsentRecordAdmin(admin.ModelAdmin):
    list_display = ['customer', 'purpose', 'granted', 'created_at']
    list_filter = ['purpose', 'granted']

# OtpCode and AuthToken are intentionally NOT registered — they're short-lived
# secrets, not something to browse in the admin.
