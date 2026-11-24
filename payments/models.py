"""Payments: a mock Razorpay/COD layer over an order (design 1c / 3g checkout).

This is a SIMULATION — no real Razorpay keys or network calls yet. It models the
shape a real gateway needs (an intent, a provider reference, a status that flips to
PAID on confirmation) so the frontends can be built and swapped onto the real SDK later.
"""

from decimal import Decimal

from django.db import models

from orders.models import Order

COD_HANDLING_FEE = Decimal('25.00')   # design: "Cash on delivery · ₹25 handling fee"


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = 'PENDING', 'Pending'
        PAID = 'PAID', 'Paid'
        FAILED = 'FAILED', 'Failed'

    class Provider(models.TextChoices):
        RAZORPAY = 'RAZORPAY', 'Razorpay'   # UPI / Card / Net banking
        COD = 'COD', 'Cash on delivery'

    # One payment per order (OneToOne stops accidental double-charging).
    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name='payment')
    provider = models.CharField(max_length=20, choices=Provider.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    handling_fee = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0'))
    amount = models.DecimalField(max_digits=10, decimal_places=2)   # order total + any fee
    provider_ref = models.CharField(max_length=64, blank=True)      # e.g. razorpay payment id
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'{self.order.code} · {self.provider} · {self.status}'
