"""Finding customers and what is known about one. Reads only.

What a customer spent is the sales of `sales.py`, so this page and the sales page agree.
"""

import re
from decimal import Decimal

from django.db.models import (
    CharField,
    Count,
    DecimalField,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
)
from django.db.models.functions import Coalesce, Replace

from accounts.models import ConsentRecord, Customer
from orders.models import Order
from orders.tax import PAISA
from payments.models import Payment
from payments.paise import to_paise

from .sales import (
    Source,
    bought,
    cash_sales,
    charged,
    given_back_outside,
    moved_refunds,
    online_sales,
    refunds,
)

PAGE_SIZE = 20
SORT = {
    'NEWEST': F('created_at').desc(),
    'LAST_ORDER': F('last_order_at').desc(nulls_last=True),
    'SPENT': F('spent').desc(),
}
MONEY = DecimalField(max_digits=14, decimal_places=2)
# Fewer digits than this are a part of a name or an order number, not of a phone.
FEWEST_PHONE_DIGITS = 4


def phone_digits(typed: str) -> str:
    """The digits to look for if this is a phone number: 0 and +91 in front do not matter."""
    typed = typed.removeprefix('+91')
    if re.search(r'[^\d\s()+./-]', typed):
        return ''
    digits = re.sub(r'\D', '', typed)
    whole_number = re.fullmatch(r'0*(?:91)?0*(\d{10})', digits)
    if whole_number:
        return whole_number[1]
    return digits if len(digits) >= FEWEST_PHONE_DIGITS else ''


def find_customers(search: str) -> QuerySet:
    """Customers whose name, phone or order number holds this text."""
    customers = Customer.objects.all()
    search = search.strip()
    if not search:
        return customers
    order = Order.objects.filter(customer=OuterRef('pk'), code__icontains=search)
    matches = Q(name__icontains=search) | Q(Exists(order))
    digits = phone_digits(search)
    if digits:
        plain = Replace(Replace('phone', Value(' ')), Value('-'))
        customers = customers.annotate(plain_phone=plain)
        matches |= Q(plain_phone__contains=digits)
    return customers.filter(matches)


def _per_customer(source: Source, result, output_field) -> Subquery:
    customer = f'{source.order}customer'
    rows = (
        source.rows.order_by().filter(**{customer: OuterRef('pk')})
        .values(customer).annotate(result=result).values('result')
    )
    return Subquery(rows, output_field=output_field)


def _rupees(source: Source):
    """What this source holds for a customer, in rupees."""
    money = _per_customer(source, Sum('money'), IntegerField() if source.in_paise else MONEY)
    if source.in_paise:
        money = money * Decimal('0.01')
    return Coalesce(money, Decimal('0'), output_field=MONEY)


def with_totals(customers: QuerySet) -> QuerySet:
    """Add how many orders each customer has, what they spent, their city and last order."""
    ordered = bought()
    newest = ordered.rows.filter(customer=OuterRef('pk')).order_by('-created_at', '-pk')
    return customers.annotate(
        orders_count=Coalesce(_per_customer(ordered, Count('pk'), IntegerField()), 0),
        spent=_rupees(online_sales()) + _rupees(cash_sales()) - _rupees(refunds()),
        last_order_at=Subquery(newest.values('created_at')[:1]),
        city=Coalesce(
            Subquery(newest.values('ship_city')[:1]), Value(''), output_field=CharField(),
        ),
    )


def customer_page(search: str, sort: str, page: int) -> dict:
    found = find_customers(search)
    first = (page - 1) * PAGE_SIZE
    rows = with_totals(found).order_by(SORT[sort], '-pk')[first:first + PAGE_SIZE]
    return {
        'count': found.count(), 'page': page, 'page_size': PAGE_SIZE,
        'results': [{
            'id': customer.pk,
            'name': customer.name,
            'phone_last4': re.sub(r'\D', '', customer.phone)[-4:],
            'city': customer.city,
            'joined_at': customer.created_at,
            'orders': customer.orders_count,
            'spent': customer.spent.quantize(PAISA),
            'last_order_at': customer.last_order_at,
        } for customer in rows],
    }


def customer_record(customer: Customer) -> dict:
    """Everything staff may see about a customer that `with_totals` was applied to."""
    orders = (
        Order.objects.filter(customer=customer).select_related('payment')
        .annotate(charged=charged(), returned_paise=_returned_paise())
        .order_by('-created_at', '-pk')
    )
    given_back = [
        source.where(**{f'{source.order}customer': customer}).total()['amount']
        for source in (refunds(), given_back_outside())
    ]
    # Oldest first, so the latest answer to each question is the one that stays.
    consents = {
        consent.purpose: consent for consent in customer.consents.order_by('created_at', 'pk')
    }
    return {
        'id': customer.pk,
        'name': customer.name,
        'phone': customer.phone,
        'joined_at': customer.created_at,
        'consents': [{
            'purpose': purpose.value, 'purpose_display': purpose.label,
            'granted': consents[purpose].granted, 'answered_at': consents[purpose].created_at,
        } for purpose in ConsentRecord.Purpose if purpose in consents],
        'totals': {
            'orders': customer.orders_count,
            'spent': customer.spent.quantize(PAISA),
            'cancelled_orders': sum(
                1 for order in orders if order.status == Order.Status.CANCELLED
            ),
            'refunded': -sum(given_back, Decimal('0.00')),
        },
        'saved_addresses': customer.addresses.order_by('-created_at', '-pk'),
        'order_addresses': _addresses_of(orders),
        'orders': [{
            'id': order.pk, 'code': order.code, 'created_at': order.created_at,
            'amount': order.charged,
            'payment_method_display': order.get_payment_method_display(),
            'payment_display': payment_words(
                order.payment_method == Order.PaymentMethod.COD, _was_paid_online(order),
                order.status, _returned(order, order.charged),
            ),
            'status': order.status, 'status_display': order.status_label,
        } for order in orders],
    }


def payment_words(is_cash: bool, is_paid_online: bool, status: str, returned: str) -> str:
    """Where the money of an order is. `returned` is NONE, PART or ALL of an online payment."""
    if is_paid_online:
        return {'NONE': 'Paid', 'PART': 'Paid, partly refunded', 'ALL': 'Refunded'}[returned]
    if status == Order.Status.CANCELLED:
        return 'Not charged'
    if is_cash:
        return 'Paid' if status == Order.Status.DELIVERED else 'To collect'
    return 'Not paid'


def _was_paid_online(order: Order) -> bool:
    payment = getattr(order, 'payment', None)
    return payment is not None and payment.status == Payment.Status.PAID


def _returned(order: Order, charged_rupees: Decimal) -> str:
    if not order.returned_paise:
        return 'NONE'
    return 'ALL' if order.returned_paise >= to_paise(charged_rupees) else 'PART'


def _returned_paise() -> Subquery:
    """What went back of the payment that paid each order. Money paid twice is another matter."""
    rows = moved_refunds().filter(
        attempt__payment__order=OuterRef('pk'),
        attempt__razorpay_payment_id=F('attempt__payment__provider_ref'),
    )
    return Subquery(
        rows.order_by().values('attempt').annotate(result=Sum('amount_paise')).values('result'),
        output_field=IntegerField(),
    )


def _addresses_of(orders) -> list[dict]:
    """Each address these orders went to, once, the latest first."""
    fields = ['name', 'phone', 'line', 'city', 'pincode', 'state']
    found = dict.fromkeys(
        tuple(getattr(order, f'ship_{field}') for field in fields) for order in orders
    )
    return [dict(zip(fields, address)) for address in found]
