"""Checkout backbone: saved addresses, coupons, orders and their line items.

Design bag/checkout screens (3b, 1c, 3c): line items tied to a lot, a coupon
(HARVEST10), free shipping over a threshold, and an order code like VAJ-24119.

Money rule: the server ALWAYS recomputes prices and totals from the database. We never
trust amounts sent by the client — a browser could lie about the price.
"""

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import models

from accounts.models import Customer
from catalog.models import Batch, ProductVariant

# Business constants (design announcement bar: "FREE SHIPPING OVER ₹799").
FREE_SHIP_THRESHOLD = Decimal('799')
SHIPPING_FLAT = Decimal('49')

# How long an online order holds its stock while the customer pays (feature 003, FR-38).
PAYMENT_WINDOW = timedelta(minutes=45)


class Address(models.Model):
    """A saved delivery address belonging to a customer (design 1c 'Where should it go?')."""

    customer = models.ForeignKey(
        Customer, on_delete=models.CASCADE, related_name='addresses',
    )
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20)
    line = models.CharField(max_length=255)
    city = models.CharField(max_length=80)
    pincode = models.CharField(max_length=10)
    state = models.CharField(max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.name}, {self.city} {self.pincode}'


class Coupon(models.Model):
    """A discount code. Either a percentage OR a flat amount off (design: HARVEST10)."""

    code = models.CharField(max_length=30, unique=True)
    percent_off = models.PositiveIntegerField(null=True, blank=True)   # e.g. 10 => 10%
    amount_off = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    min_subtotal = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal('0'))
    is_active = models.BooleanField(default=True)
    # Advertised on the storefront (GET /api/offers/). Off by default so a private
    # code (a partner's, a one-off apology) is never shown unless staff opt in.
    # Display only: it has no effect on whether or how the coupon applies.
    is_public = models.BooleanField(default=False)

    def __str__(self):
        return self.code

    def discount_for(self, subtotal):
        """How many rupees this coupon takes off the given subtotal (0 if it doesn't apply)."""
        if not self.is_active or subtotal < self.min_subtotal:
            return Decimal('0.00')
        if self.percent_off:
            discount = (subtotal * Decimal(self.percent_off) / Decimal('100'))
        elif self.amount_off:
            discount = self.amount_off
        else:
            return Decimal('0.00')
        # Never discount more than the subtotal; round to paise.
        return min(discount, subtotal).quantize(Decimal('0.01'))


class OrderQuerySet(models.QuerySet):
    def for_the_mill(self):
        """Orders the mill may work on: every one that is not waiting for its payment."""
        return self.filter(payment_due_at__isnull=True)


class Order(models.Model):
    """A placed order: a snapshot of what was bought, for how much, and where it ships."""

    class Status(models.TextChoices):
        PENDING = 'PENDING', 'To pack'      # design state "TO PACK"
        PACKED = 'PACKED', 'Packed'
        SHIPPED = 'SHIPPED', 'Shipped'
        DELIVERED = 'DELIVERED', 'Delivered'
        CANCELLED = 'CANCELLED', 'Cancelled'

    class PaymentMethod(models.TextChoices):
        UPI = 'UPI', 'UPI'
        CARD = 'CARD', 'Card'
        NETBANKING = 'NETBANKING', 'Net banking'
        COD = 'COD', 'Cash on delivery'

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name='orders')
    code = models.CharField(max_length=20, unique=True, blank=True)   # VAJ-24119, set on save
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    payment_method = models.CharField(
        max_length=20, choices=PaymentMethod.choices, default=PaymentMethod.UPI,
    )

    # Delivery address snapshot (copied at checkout so later edits don't rewrite history).
    ship_name = models.CharField(max_length=120)
    ship_phone = models.CharField(max_length=20)
    ship_line = models.CharField(max_length=255)
    ship_city = models.CharField(max_length=80)
    ship_pincode = models.CharField(max_length=10)
    ship_state = models.CharField(max_length=80)

    # Money — all recomputed server-side and frozen here.
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    shipping = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    # GST charged on top of the goods (PRD FR-33): the sum of the lines' tax_amount.
    # Orders placed before GST was introduced keep 0 here.
    tax = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    total = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    coupon_code = models.CharField(max_length=30, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    # Set while an online order is unpaid: the customer must start paying before this.
    # Empty once paid or cancelled, for cash on delivery, and for orders older than this field.
    payment_due_at = models.DateTimeField(null=True, blank=True)
    # The client's own key for the request that placed this order; empty if it sent none.
    request_key = models.CharField(max_length=40, blank=True, default='')

    objects = OrderQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']
        constraints = [
            # An unpaid online order can never be packed, whoever writes the row.
            models.CheckConstraint(
                condition=models.Q(payment_due_at__isnull=True) | models.Q(status='PENDING'),
                name='payment_due_only_while_pending',
            ),
            models.UniqueConstraint(
                fields=['customer', 'request_key'], condition=~models.Q(request_key=''),
                name='one_order_per_request_key',
            ),
        ]

    def __str__(self):
        return self.code or f'Order #{self.pk}'

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)                 # save first so we have a primary key
        if not self.code:                             # then derive a human code from it
            self.code = f'VAJ-{24118 + self.pk}'      # confirmed brand, not mock prefix
            super().save(update_fields=['code'])

    @property
    def status_label(self):
        """The status in words; an unpaid online order is not "To pack" yet."""
        if self.payment_due_at is not None:
            return 'Awaiting payment'
        return self.get_status_display()


class Cancellation(models.Model):
    """Who cancelled an order, when and why. One row per order: it is cancelled once.

    Orders cancelled before this was recorded have none.
    """

    class By(models.TextChoices):
        CUSTOMER = 'CUSTOMER', 'The customer'
        MILL = 'MILL', 'The mill'
        SHOP = 'SHOP', 'Automatic'

    class Reason(models.TextChoices):
        CHANGED_MIND = 'CHANGED_MIND', 'I changed my mind'
        ORDERED_BY_MISTAKE = 'ORDERED_BY_MISTAKE', 'I ordered by mistake'
        WRONG_DETAILS = 'WRONG_DETAILS', 'The address or phone number is wrong'
        TOO_SLOW = 'TOO_SLOW', 'It takes too long'
        CUSTOMER_ASKED = 'CUSTOMER_ASKED', 'The customer asked for it'
        OUT_OF_STOCK = 'OUT_OF_STOCK', 'Not enough stock'
        CANNOT_DELIVER = 'CANNOT_DELIVER', 'We cannot deliver there'
        OTHER = 'OTHER', 'Another reason'
        NOT_GIVEN = 'NOT_GIVEN', 'No reason given'
        NOT_PAID = 'NOT_PAID', 'Not paid in time'
        REFUNDED = 'REFUNDED', 'Refunded in full'

    order = models.OneToOneField(Order, on_delete=models.CASCADE, related_name='cancellation')
    cancelled_by = models.CharField(max_length=20, choices=By.choices)
    staff = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name='order_cancellations',
    )
    reason = models.CharField(max_length=20, choices=Reason.choices)
    note = models.CharField(max_length=200, blank=True)   # for staff only
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.order} · {self.cancelled_by}'


class OrderItem(models.Model):
    """One line on an order. Price is snapshotted so it never changes after purchase."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    variant = models.ForeignKey(ProductVariant, on_delete=models.PROTECT)
    batch = models.ForeignKey(
        Batch, on_delete=models.PROTECT, null=True, blank=True,
        help_text='Lot reserved for this line at checkout.',
    )
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=8, decimal_places=2)   # price at time of order
    line_total = models.DecimalField(max_digits=10, decimal_places=2)
    # GST snapshot (PRD FR-33): the product's rate when the order was placed, the
    # value it was charged on (line total minus this line's share of any coupon
    # discount) and the resulting tax. Frozen, like the price.
    tax_rate = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0'))
    taxable_value = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))
    tax_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal('0'))

    def __str__(self):
        return f'{self.quantity} × {self.variant} on {self.order}'


class WholesaleQuote(models.Model):
    """A wholesale enquiry and the mill team's quote lifecycle."""

    class Status(models.TextChoices):
        NEW = 'NEW', 'New'
        QUOTED = 'QUOTED', 'Quoted'
        WON = 'WON', 'Won'
        CLOSED = 'CLOSED', 'Closed'

    business_name = models.CharField(max_length=160)
    contact_name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20)
    email = models.EmailField(blank=True)
    quantity_kg = models.DecimalField(max_digits=9, decimal_places=2)
    product_form = models.CharField(max_length=20, choices=ProductVariant.Form.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    quote_value = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.business_name} · {self.quantity_kg} kg'
