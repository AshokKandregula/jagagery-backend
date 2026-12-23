"""Fulfilment: the parcel + its journey (design 1d / 3h order tracking).

A Shipment is the physical parcel for an order (courier + AWB). TrackingEvents are the
timeline stops ("Packed at the mill", "Left Rajahmundry hub", "Out for delivery") that
travel with the parcel — the design shows the batch/lot travelling alongside it.
"""

from django.db import models
from django.utils import timezone

from orders.models import Order


class Shipment(models.Model):
    class Status(models.TextChoices):
        READY = 'READY', 'Ready to ship'
        IN_TRANSIT = 'IN_TRANSIT', 'In transit'
        OUT_FOR_DELIVERY = 'OUT_FOR_DELIVERY', 'Out for delivery'
        DELIVERED = 'DELIVERED', 'Delivered'

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name='shipment')
    courier = models.CharField(max_length=60, default='Delhivery')
    awb = models.CharField(max_length=40, blank=True)          # air waybill / tracking no.
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.READY)
    expected_delivery = models.DateField(null=True, blank=True)
    delivery_partner_name = models.CharField(max_length=80, blank=True)
    delivery_partner_phone = models.CharField(max_length=20, blank=True)
    map_latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    map_longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.order.code} · {self.courier} {self.awb}'.strip()


class TrackingEvent(models.Model):
    """One stop on the parcel's journey, shown as a row in the tracking timeline."""

    shipment = models.ForeignKey(
        Shipment, on_delete=models.CASCADE, related_name='events',
    )
    label = models.CharField(max_length=120)               # "Out for delivery"
    detail = models.CharField(max_length=200, blank=True)  # "Kanakapura Road hub · Ramesh K."
    happened_at = models.DateTimeField()

    class Meta:
        ordering = ['happened_at']    # oldest first — the journey reads top to bottom

    def __str__(self):
        return f'{self.label} @ {timezone.localtime(self.happened_at):%d %b %H:%M}'
