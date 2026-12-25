"""Payments: cash on delivery, and online payment through Razorpay.

`Payment` is what an order owes and whether it is paid. For online orders the ledger
below it records every try (`PaymentAttempt`), every refund (`PaymentRefund`) and every
webhook delivery already handled (`RazorpayEvent`). The ledger counts in whole paise;
`Payment` keeps decimal rupees like the order it belongs to.

No phone number, email, card number or full UPI id is stored here.
"""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import F, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from orders.models import Order

from .paise import from_paise

COD_HANDLING_FEE = Decimal('25.00')   # design: "Cash on delivery · ₹25 handling fee"


def handling_fee_for(order: Order) -> Decimal:
    """What this order costs on top of its total because of how it is paid."""
    is_cash = order.payment_method == Order.PaymentMethod.COD
    return COD_HANDLING_FEE if is_cash else Decimal('0.00')


def cash_amount_for(order: Order) -> Decimal:
    """What this order costs when it is paid in cash on delivery."""
    return order.total + COD_HANDLING_FEE


class Payment(models.Model):
    """What one order owes, and whether it is paid."""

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
    currency = models.CharField(max_length=3, default='INR')
    # The Razorpay order the customer pays; every retry uses the same one.
    razorpay_order_id = models.CharField(max_length=40, unique=True, null=True, blank=True)
    provider_ref = models.CharField(max_length=64, blank=True)   # the Razorpay payment that paid
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    # Set when the payment that paid went back and a second one took its place.
    taken_over_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f'{self.order.code} · {self.provider} · {self.status}'

    @property
    def can_be_paid_now(self):
        """True if the customer may open the Razorpay window for this payment."""
        return (
            self.provider == self.Provider.RAZORPAY
            and self.razorpay_order_id is not None
            and self.status != self.Status.PAID
            and may_be_paid(self.order)
            and not self.has_authorized_attempt
        )

    @property
    def has_authorized_attempt(self):
        """True while a bank holds the money and Razorpay has not collected it yet."""
        return self.attempts.filter(status=PaymentAttempt.Status.AUTHORIZED).exists()


def may_be_paid(order) -> bool:
    """An order can be paid until it is cancelled or its time to pay has passed."""
    in_time = order.payment_due_at is None or timezone.now() < order.payment_due_at
    return order.status == Order.Status.PENDING and in_time


def may_switch_to_cash(order) -> bool:
    """An unpaid online order can become cash on delivery, unless a bank holds its money."""
    if order.payment_due_at is None or not may_be_paid(order):
        return False
    payment = Payment.objects.filter(order=order).first()
    return payment is None or not payment.has_authorized_attempt


class PaymentAttemptQuerySet(models.QuerySet):
    def to_give_back(self):
        """Captured money we should not keep, with what is left of it as `owed_paise`.

        That is all money of a cancelled order, and any payment besides the one that paid
        the order: paid twice, or with a wrong amount.
        """
        refunded = (
            PaymentRefund.objects.not_failed().filter(attempt=OuterRef('pk'))
            .order_by().values('attempt').annotate(sum=Sum('amount_paise')).values('sum')
        )
        paid_a_live_order = (
            Q(payment__status=Payment.Status.PAID)
            & Q(payment__provider_ref=F('razorpay_payment_id'))
            & ~Q(payment__order__status=Order.Status.CANCELLED)
        )
        already_back = Coalesce(Subquery(refunded), 0, output_field=models.BigIntegerField())
        return (
            self.filter(status=PaymentAttempt.Status.CAPTURED)
            .exclude(paid_a_live_order)
            .annotate(owed_paise=F('amount_paise') - already_back)
            .filter(owed_paise__gt=0)
        )

    def without_a_failed_refund(self):
        """Leaves out money whose refund Razorpay refused: a person decides about that."""
        return self.exclude(refunds__status=PaymentRefund.Status.FAILED)


class PaymentAttempt(models.Model):
    """One try to pay, as Razorpay last described it. Refunds are rows of their own."""

    class Status(models.TextChoices):
        CREATED = 'CREATED', 'Created'
        FAILED = 'FAILED', 'Failed'
        AUTHORIZED = 'AUTHORIZED', 'Authorised'
        CAPTURED = 'CAPTURED', 'Captured'

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='attempts')
    razorpay_payment_id = models.CharField(max_length=40, unique=True)
    amount_paise = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=20, choices=Status.choices)
    method = models.CharField(max_length=32, blank=True)          # upi, card, netbanking, wallet
    upi_id_masked = models.CharField(max_length=128, blank=True)  # 'l***@okbank'
    error_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PaymentAttemptQuerySet.as_manager()

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'{self.razorpay_payment_id} · {self.status}'

    @property
    def amount(self):
        return from_paise(self.amount_paise)

    @property
    def refundable_paise(self):
        """What is left to refund; a refund still on its way already counts as gone."""
        if self.status != self.Status.CAPTURED:
            return 0
        refunded = self.refunds.not_failed().aggregate(sum=Sum('amount_paise'))['sum'] or 0
        return self.amount_paise - refunded


class PaymentRefundQuerySet(models.QuerySet):
    def not_failed(self):
        return self.exclude(status=PaymentRefund.Status.FAILED)


class PaymentRefund(models.Model):
    """Money going back to the customer. The row is written before Razorpay is asked."""

    class Status(models.TextChoices):
        REQUESTED = 'REQUESTED', 'Requested'   # reserved here; Razorpay has not confirmed it
        PENDING = 'PENDING', 'Pending'
        PROCESSED = 'PROCESSED', 'Processed'
        FAILED = 'FAILED', 'Failed'

    attempt = models.ForeignKey(PaymentAttempt, on_delete=models.PROTECT, related_name='refunds')
    # Sent to Razorpay with every try, so one request can never refund twice.
    idempotency_key = models.CharField(max_length=64, unique=True)
    razorpay_refund_id = models.CharField(max_length=40, unique=True, null=True, blank=True)
    amount_paise = models.PositiveBigIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.REQUESTED)
    reason = models.CharField(max_length=200, blank=True)
    # Empty when the refund was made in the Razorpay dashboard.
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name='payment_refunds',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PaymentRefundQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at', '-id']
        constraints = [
            models.CheckConstraint(condition=Q(amount_paise__gt=0), name='refund_amount_positive'),
        ]

    def __str__(self):
        return f'Refund {self.idempotency_key} · {self.status}'

    @property
    def amount(self):
        return from_paise(self.amount_paise)


class RazorpayEvent(models.Model):
    """A webhook delivery already handled, so a second copy is recognised."""

    class Outcome(models.TextChoices):
        PROCESSED = 'PROCESSED', 'Processed'
        IGNORED = 'IGNORED', 'Ignored'

    event_id = models.CharField(max_length=64, unique=True)   # header X-Razorpay-Event-Id
    event_type = models.CharField(max_length=64)
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.event_type} · {self.outcome}'
