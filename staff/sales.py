"""What a sale is, and the sales of a period.

Online money counts on the day it is paid, cash on the day it is delivered, a refund on the
day it is made. The page and the orders behind each number read the same sources, so they
cannot disagree.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import (
    Case,
    CharField,
    Count,
    DecimalField,
    Exists,
    F,
    Min,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce, TruncDate
from django.utils import timezone

from orders.models import Order
from orders.tax import PAISA
from payments.models import COD_HANDLING_FEE, Payment, PaymentAttempt, PaymentRefund
from payments.paise import from_paise

from .periods import ONE_DAY, Period, buckets, previous_period

# The most rows sent for one number; the count and the amount still cover them all.
MOST_ROWS = 500

CASH, UPI, CARD, NETBANKING, OTHER_ONLINE = PAYMENT_TYPES = (
    'CASH', 'UPI', 'CARD', 'NETBANKING', 'OTHER_ONLINE',
)
RUPEES = DecimalField(max_digits=12, decimal_places=2)
NOT_DELIVERED = [Order.Status.PENDING, Order.Status.PACKED, Order.Status.SHIPPED]

_PAID_THE_ORDER = Q(
    payment__status=Payment.Status.PAID, payment__provider_ref=F('razorpay_payment_id'),
)
_PAID_A_SALE = _PAID_THE_ORDER & ~Q(payment__order__status=Order.Status.CANCELLED)


@dataclass(frozen=True)
class Source:
    """Rows of one kind of money, each with `at` (when it counts) and `money` (how much)."""

    rows: QuerySet
    kind: str
    order: str = ''   # the path from a row to its order
    in_paise: bool = False
    sign: int = 1

    def within(self, period: Period) -> 'Source':
        start, end = _moments(period)
        return self.where(at__gte=start, at__lt=end)

    def where(self, *conditions, **filters) -> 'Source':
        return replace(self, rows=self.rows.filter(*conditions, **filters))

    def rupees(self, money) -> Decimal:
        """A sum or an amount as the database gave it, signed, in rupees."""
        if money is None:
            return Decimal('0.00')
        return self.sign * (from_paise(money) if self.in_paise else money.quantize(PAISA))

    def total(self) -> dict:
        found = self.rows.aggregate(count=Count('pk'), money_sum=Sum('money'))
        return {'orders': found['count'], 'amount': self.rupees(found['money_sum'])}

    def newest(self) -> list[dict]:
        order = self.order
        found = self.rows.order_by('-at', '-pk').values_list(
            f'{order}id', f'{order}code', f'{order}ship_name', f'{order}status', 'at', 'money',
        )[:MOST_ROWS]
        return [{
            'order': pk, 'code': code, 'customer_name': name, 'happened_at': at,
            'kind': self.kind, 'status': status,
            'status_display': Order.Status(status).label, 'amount': self.rupees(money),
        } for pk, code, name, status, at, money in found]


def _moments(period: Period) -> tuple[datetime, datetime]:
    """The first moment of the period in the shop's time zone, and the first one after it."""
    return tuple(
        timezone.make_aware(datetime.combine(day, time.min))
        for day in (period.first_day, period.last_day + ONE_DAY)
    )


def online_sales() -> Source:
    """Orders paid online and not cancelled, with the method the customer paid with."""
    method = PaymentAttempt.objects.filter(razorpay_payment_id=OuterRef('provider_ref'))
    rows = (
        Payment.objects
        .filter(provider=Payment.Provider.RAZORPAY, status=Payment.Status.PAID)
        .exclude(order__status=Order.Status.CANCELLED)
        .annotate(paid_with=Subquery(method.values('method')[:1]))
        .annotate(
            at=F('paid_at'), money=F('amount'),
            type=Case(
                When(paid_with='upi', then=Value(UPI)),
                When(paid_with='card', then=Value(CARD)),
                When(paid_with='netbanking', then=Value(NETBANKING)),
                default=Value(OTHER_ONLINE), output_field=CharField(),
            ),
        )
    )
    return Source(rows, 'SALE', order='order__')


def charged() -> Coalesce:
    """What an order costs the customer. Without a payment row that is what one would say:
    the total, and for cash the fee."""
    return Coalesce(
        F('payment__amount'),
        Case(
            When(payment_method=Order.PaymentMethod.COD, then=F('total') + COD_HANDLING_FEE),
            default=F('total'), output_field=RUPEES,
        ),
        output_field=RUPEES,
    )


def _cash_orders() -> QuerySet:
    """Orders paid in cash, with what the courier collects. The payment decides, not the method
    on the order, so no order is both cash and online."""
    paid_online = Q(
        payment__provider=Payment.Provider.RAZORPAY, payment__status=Payment.Status.PAID,
    )
    is_cash = (
        Q(payment__provider=Payment.Provider.COD)
        | Q(payment_method=Order.PaymentMethod.COD)
    )
    return Order.objects.filter(is_cash).exclude(paid_online).annotate(
        type=Value(CASH, output_field=CharField()), money=charged(),
    )


def cash_sales() -> Source:
    """Cash orders that were delivered. Those without a delivery date are in no period."""
    rows = _cash_orders().filter(status=Order.Status.DELIVERED).annotate(at=F('delivered_at'))
    return Source(rows, 'SALE')


def undated_cash() -> Source:
    rows = _cash_orders().filter(status=Order.Status.DELIVERED, delivered_at=None)
    return Source(rows.annotate(at=F('created_at')), 'SALE')


def cash_to_collect() -> Source:
    rows = _cash_orders().filter(status__in=NOT_DELIVERED).annotate(at=F('created_at'))
    return Source(rows, 'TO_COLLECT')


def moved_refunds() -> QuerySet:
    """Refunds Razorpay has. One that was only requested has not moved any money yet."""
    return PaymentRefund.objects.filter(
        status__in=[PaymentRefund.Status.PENDING, PaymentRefund.Status.PROCESSED],
    )


def _refunds(of_a_sale: bool) -> Source:
    attempts = PaymentAttempt.objects.filter(_PAID_A_SALE, pk=OuterRef('attempt'))
    paid_a_sale = Exists(attempts)
    rows = moved_refunds().filter(paid_a_sale if of_a_sale else ~paid_a_sale)
    return Source(
        rows.annotate(at=F('created_at'), money=F('amount_paise')),
        'REFUND', order='attempt__payment__order__', in_paise=True, sign=-1,
    )


def refunds() -> Source:
    """Money given back for orders that are sales."""
    return _refunds(of_a_sale=True)


def given_back_outside() -> Source:
    """Money given back that was never in sales."""
    return _refunds(of_a_sale=False)


def paid_outside() -> Source:
    """Money Razorpay took that is no sale: the order was cancelled, or paid twice."""
    rows = (
        PaymentAttempt.objects.filter(status=PaymentAttempt.Status.CAPTURED)
        .exclude(_PAID_A_SALE)
        .annotate(
            # A captured try never changes again, so its last change is when it was captured.
            at=Case(When(_PAID_THE_ORDER, then=F('payment__paid_at')), default=F('updated_at')),
            money=F('amount_paise'),
        )
    )
    return Source(rows, 'OUTSIDE', order='payment__order__', in_paise=True)


def placed_orders(*statuses) -> Source:
    """Orders placed, whatever was paid. One waiting for its payment is not placed yet."""
    rows = Order.objects.for_the_mill().filter(status__in=statuses or Order.Status.values)
    return Source(rows.annotate(at=F('created_at'), money=charged()), 'PLACED')


def bought() -> Source:
    """Orders placed and not cancelled."""
    return placed_orders(*NOT_DELIVERED, Order.Status.DELIVERED)


def _first_order_within(period: Period) -> QuerySet:
    """The customers whose first order was placed in this period."""
    start, end = _moments(period)
    return (
        bought().rows.order_by().values('customer').annotate(first=Min('created_at'))
        .filter(first__gte=start, first__lt=end).values('customer')
    )


def orders_behind(which: str, period: Period) -> dict:
    """The rows that make up one number of the page, newest first."""
    sales = [online_sales(), cash_sales()]
    sources = {
        'TOTAL': [*sales, refunds()],
        'ORDERS': sales,
        'CASH': [cash_sales()],
        'REFUNDS': [refunds()],
        'CASH_TO_COLLECT': [cash_to_collect()],
        'OUTSIDE_PAID': [paid_outside()],
        'OUTSIDE_GIVEN_BACK': [given_back_outside()],
        'CUSTOMERS': [bought()],
        'NEW_CUSTOMERS': [bought().where(customer__in=_first_order_within(period))],
        **{kind: [online_sales().where(type=kind)] for kind in PAYMENT_TYPES if kind != CASH},
        **{status: [placed_orders(status)] for status in Order.Status.values},
    }
    if which == 'CASH_UNDATED':
        chosen = [undated_cash()]
    else:
        chosen = [source.within(period) for source in sources[which]]
    totals = [source.total() for source in chosen]
    rows = [row for source in chosen for row in source.newest()]
    rows.sort(key=lambda row: row['happened_at'], reverse=True)
    return {
        'count': sum(total['orders'] for total in totals),
        'amount': sum((total['amount'] for total in totals), Decimal('0.00')),
        'rows': rows[:MOST_ROWS],
    }


def sales_report(kind: str, period: Period, group: str) -> dict:
    """Everything the sales page shows for a period and the one before."""
    before = previous_period(kind, period)
    days = _sales_by_day(Period(before.first_day, period.last_day))
    placed = placed_orders().within(period).rows.order_by()
    by_status = dict(placed.values_list('status').annotate(Count('pk')))
    return {
        'group': group,
        'current': _summary(days, period),
        'previous': _summary(days, before),
        'payment_types': [
            {'type': name, **_add_up(day for day in days
                                     if day['type'] == name and day['day'] in period)}
            for name in PAYMENT_TYPES
        ],
        'refunds': _unsigned(refunds().within(period).total()),
        'cash_to_collect': cash_to_collect().within(period).total(),
        'outside_sales': {
            'paid': paid_outside().within(period).total(),
            'given_back': _unsigned(given_back_outside().within(period).total()),
        },
        'undated_cash': undated_cash().total(),
        'chart': _chart(days, period, group),
        'statuses': [
            {'status': status.value, 'status_display': status.label,
             'orders': by_status.get(status.value, 0)}
            for status in Order.Status
        ],
    }


def _sales_by_day(period: Period) -> list[dict]:
    """One row per day and payment type; refunds are rows without a type, below zero."""
    found = []
    for source, tax in ((online_sales(), 'order__tax'), (cash_sales(), 'tax')):
        rows = (
            source.within(period).rows.order_by()
            .annotate(day=TruncDate('at')).values('day', 'type')
            .annotate(orders=Count('pk'), money_sum=Sum('money'), gst=Sum(tax))
        )
        found += [{
            'day': row['day'], 'type': row['type'], 'orders': row['orders'],
            'amount': source.rupees(row['money_sum']), 'gst': row['gst'].quantize(PAISA),
        } for row in rows]
    given_back = refunds()
    rows = (
        given_back.within(period).rows.order_by()
        .annotate(day=TruncDate('at')).values('day')
        .annotate(orders=Count('pk'), money_sum=Sum('money'))
    )
    found += [{
        'day': row['day'], 'type': None, 'orders': row['orders'],
        'amount': given_back.rupees(row['money_sum']), 'gst': Decimal('0.00'),
    } for row in rows]
    return found


def _add_up(days) -> dict:
    """Orders and money of these rows. A refund lowers the money and is no order."""
    orders, amount = 0, Decimal('0.00')
    for day in days:
        amount += day['amount']
        if day['type'] is not None:
            orders += day['orders']
    return {'orders': orders, 'amount': amount}


def _summary(days: list[dict], period: Period) -> dict:
    inside = [day for day in days if day['day'] in period]
    total = _add_up(inside)
    sold = _add_up(day for day in inside if day['type'] is not None)
    average = Decimal('0.00')
    if sold['orders']:
        average = (sold['amount'] / sold['orders']).quantize(PAISA, rounding=ROUND_HALF_UP)
    return {
        'first_day': period.first_day, 'last_day': period.last_day,
        'total_sales': total['amount'], 'orders': total['orders'], 'average_order': average,
        'gst': sum((day['gst'] for day in inside), Decimal('0.00')),
        'customers': bought().within(period).rows.order_by().aggregate(
            found=Count('customer', distinct=True),
        )['found'],
        'new_customers': _first_order_within(period).count(),
    }


def _chart(days: list[dict], period: Period, group: str) -> list[dict]:
    by_day = defaultdict(list)
    for day in days:
        by_day[day['day']].append(day)
    return [
        {
            'first_day': bar.first_day, 'last_day': bar.last_day,
            **_add_up(row for day in bar.each_day() for row in by_day[day]),
        }
        for bar in buckets(period, group)
    ]


def _unsigned(total: dict) -> dict:
    return {**total, 'amount': -total['amount']}
