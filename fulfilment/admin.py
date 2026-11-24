from django.contrib import admin

from .models import Shipment, TrackingEvent


class TrackingEventInline(admin.TabularInline):
    model = TrackingEvent
    extra = 1   # the mill adds journey stops here


@admin.register(Shipment)
class ShipmentAdmin(admin.ModelAdmin):
    list_display = ['order', 'courier', 'awb', 'status', 'expected_delivery']
    list_filter = ['status', 'courier']
    search_fields = ['order__code', 'awb']
    inlines = [TrackingEventInline]
