"""Sales added up for staff: what counts, on which day, and which orders are behind it."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from itertools import count
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from rest_framework.test import APITestCase

from accounts.models import AuthToken, Customer
from orders.models import Order
from payments.models import Payment, PaymentAttempt, PaymentRefund

DAY = date(2026, 6, 17)   # a Wednesday
YESTERDAY = DAY - timedelta(days=1)

numbers = count(1)


def in_india(day, clock='12:00'):
    moment = datetime.combine(day, time.fromisoformat(clock), ZoneInfo('Asia/Kolkata'))
    return moment.astimezone(UTC)


def make_order(customer, total='427.00', placed=DAY, delivered=None, **fields):
    """An order worth `total`, of which 18.00 is GST."""
    order = Order.objects.create(**{
        'customer': customer, 'payment_method': 'COD', 'total': Decimal(total),
        'tax': Decimal('18.00'), 'ship_name': 'Test Customer', 'ship_phone': '+919000000001',
        'ship_line': '1 Test Street', 'ship_city': 'Anakapalli', 'ship_pincode': '531001',
        'ship_state': 'Andhra Pradesh', **fields,
    })
    if delivered is not None:
        order.status, order.delivered_at = Order.Status.DELIVERED, in_india(delivered)
        order.save()
    Order.objects.filter(pk=order.pk).update(created_at=in_india(placed))
    return order


def make_cash_order(customer, total='427.00', fee='25.00', **fields):
    order = make_order(customer, total, **fields)
    Payment.objects.create(
        order=order, provider='COD', handling_fee=Decimal(fee),
        amount=Decimal(total) + Decimal(fee),
    )
    return order


def capture(payment, amount, method='upi', at=None):
    """Razorpay took this money for the payment."""
    attempt = PaymentAttempt.objects.create(
        payment=payment, razorpay_payment_id=f'pay_{next(numbers)}', currency='INR',
        amount_paise=int(Decimal(amount) * 100), status='CAPTURED', method=method,
    )
    if at is not None:
        PaymentAttempt.objects.filter(pk=attempt.pk).update(updated_at=at)
    return attempt


def make_paid_order(customer, total='427.00', paid=DAY, clock='12:00', method='upi', **fields):
    order = make_order(customer, total, payment_method='UPI', **fields)
    payment = Payment.objects.create(
        order=order, provider='RAZORPAY', status='PAID', amount=Decimal(total),
        paid_at=in_india(paid, clock),
    )
    payment.provider_ref = capture(payment, total, method, payment.paid_at).razorpay_payment_id
    payment.save()
    return order


def refund(attempt, amount, day=DAY, status='PROCESSED'):
    made = PaymentRefund.objects.create(
        attempt=attempt, idempotency_key=f'key-{next(numbers)}', status=status,
        amount_paise=int(Decimal(amount) * 100),
    )
    PaymentRefund.objects.filter(pk=made.pk).update(created_at=in_india(day))
    return made


class SalesTestCase(APITestCase):
    """Signed-in staff and one customer, at noon on DAY in India. Holds no tests itself."""

    def setUp(self):
        self.enterContext(patch('django.utils.timezone.now', return_value=in_india(DAY)))
        User.objects.create_user(username='mill', password='demo-pass', is_staff=True)
        token = self.client.post('/api/staff/auth/login/', {
            'username': 'mill', 'password': 'demo-pass',
        }, format='json').data['token']
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        self.customer = Customer.objects.create(phone='+919000000001')

    def sales(self, **query):
        response = self.client.get('/api/staff/sales/', {'period': 'today', **query})
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()

    def orders(self, which, first=DAY, last=DAY):
        response = self.client.get('/api/staff/sales/orders/', {
            'first_day': first, 'last_day': last, 'set': which,
        })
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()

    def by_type(self, sales):
        return {row['type']: (row['orders'], row['amount']) for row in sales['payment_types']}


class WhatCountsTests(SalesTestCase):
    def test_an_online_order_counts_on_the_day_it_is_paid(self):
        make_paid_order(self.customer, placed=YESTERDAY, paid=DAY)

        sales = self.sales()

        self.assertEqual(sales['current']['total_sales'], '427.00')
        self.assertEqual(sales['current']['orders'], 1)
        self.assertEqual(sales['current']['gst'], '18.00')
        self.assertEqual(sales['previous']['total_sales'], '0.00')

    def test_a_day_starts_at_midnight_in_india(self):
        make_paid_order(self.customer, '100.00', paid=DAY, clock='00:00')
        make_paid_order(self.customer, '30.00', paid=YESTERDAY, clock='23:59')

        sales = self.sales()

        self.assertEqual(sales['current']['total_sales'], '100.00')
        self.assertEqual(sales['previous']['total_sales'], '30.00')
        self.assertEqual(self.orders('TOTAL')['amount'], '100.00')

    def test_cash_counts_with_its_fee_on_the_day_it_is_delivered(self):
        make_cash_order(self.customer, placed=YESTERDAY, delivered=DAY)

        sales = self.sales()

        self.assertEqual(self.by_type(sales)['CASH'], (1, '452.00'))
        self.assertEqual(sales['current']['total_sales'], '452.00')
        self.assertEqual(sales['previous']['total_sales'], '0.00')

    def test_today_starts_at_midnight_in_india_whatever_the_day_is_in_utc(self):
        make_paid_order(self.customer, '100.00', paid=DAY, clock='00:10')

        with patch('django.utils.timezone.now', return_value=in_india(DAY, '00:30')):
            current = self.sales()['current']

        self.assertEqual((current['first_day'], current['total_sales']), ('2026-06-17', '100.00'))

    def test_the_fee_that_was_charged_counts_not_todays_fee(self):
        make_cash_order(self.customer, fee='30.00', delivered=DAY)

        self.assertEqual(self.by_type(self.sales())['CASH'], (1, '457.00'))

    def test_what_happened_before_the_period_is_left_out_everywhere(self):
        make_cash_order(self.customer, placed=YESTERDAY, status='SHIPPED')
        old = make_paid_order(self.customer, placed=YESTERDAY, paid=YESTERDAY, status='CANCELLED')
        refund(old.payment.attempts.get(), '427.00', YESTERDAY)
        nothing = {'orders': 0, 'amount': '0.00'}

        sales = self.sales()

        self.assertEqual(sales['cash_to_collect'], nothing)
        self.assertEqual(sales['outside_sales'], {'paid': nothing, 'given_back': nothing})
        self.assertEqual({row['orders'] for row in sales['statuses']}, {0})
        for which in ('CASH_TO_COLLECT', 'OUTSIDE_PAID', 'OUTSIDE_GIVEN_BACK', 'SHIPPED'):
            with self.subTest(set=which):
                self.assertEqual(self.orders(which)['count'], 0)
                self.assertEqual(self.orders(which, YESTERDAY, YESTERDAY)['count'], 1)

    def test_a_try_that_took_no_money_is_not_money_outside_sales(self):
        order = make_paid_order(self.customer)
        for number, status in enumerate(('FAILED', 'AUTHORIZED', 'CREATED')):
            PaymentAttempt.objects.create(
                payment=order.payment, razorpay_payment_id=f'try_{number}', currency='INR',
                amount_paise=42700, status=status,
            )

        self.assertEqual(self.sales()['outside_sales']['paid'], {'orders': 0, 'amount': '0.00'})

    def test_cash_on_its_way_is_still_to_collect_and_not_a_sale(self):
        for status in ('PENDING', 'PACKED', 'SHIPPED'):
            make_cash_order(self.customer, status=status)
        make_cash_order(self.customer, status='CANCELLED')

        sales = self.sales()

        self.assertEqual(sales['cash_to_collect'], {'orders': 3, 'amount': '1356.00'})
        self.assertEqual(sales['current']['total_sales'], '0.00')

    def test_a_cash_order_without_a_payment_row_is_worth_its_total_and_the_fee(self):
        make_order(self.customer, delivered=DAY)

        self.assertEqual(self.by_type(self.sales())['CASH'], (1, '452.00'))

    def test_the_method_is_the_one_really_paid_with(self):
        for method in ('upi', 'card', 'netbanking', 'wallet', 'emi'):
            make_paid_order(self.customer, '10.00', method=method)
        old = make_paid_order(self.customer, '10.00')
        PaymentAttempt.objects.filter(payment__order=old).delete()

        types = self.by_type(self.sales())

        self.assertEqual(types, {
            'CASH': (0, '0.00'), 'UPI': (1, '10.00'), 'CARD': (1, '10.00'),
            'NETBANKING': (1, '10.00'), 'OTHER_ONLINE': (3, '30.00'),
        })

    def test_unpaid_orders_are_never_sales(self):
        waiting = make_order(
            self.customer, payment_method='UPI', payment_due_at=in_india(DAY, '13:00'),
        )
        Payment.objects.create(order=waiting, provider='RAZORPAY', amount=waiting.total)

        sales = self.sales()

        self.assertEqual(sales['current']['total_sales'], '0.00')
        self.assertEqual(sales['current']['customers'], 0)
        self.assertEqual({row['orders'] for row in sales['statuses']}, {0})

    def test_a_cancelled_order_is_no_sale_and_its_money_is_shown_apart(self):
        order = make_paid_order(self.customer, status='CANCELLED')
        refund(order.payment.attempts.get(), '427.00')

        sales = self.sales()

        self.assertEqual(sales['current']['total_sales'], '0.00')
        self.assertEqual(sales['refunds'], {'orders': 0, 'amount': '0.00'})
        self.assertEqual(sales['outside_sales'], {
            'paid': {'orders': 1, 'amount': '427.00'},
            'given_back': {'orders': 1, 'amount': '427.00'},
        })

    def test_money_paid_twice_is_no_sale_and_its_return_is_no_refund_of_one(self):
        order = make_paid_order(self.customer)
        extra = capture(order.payment, '427.00', at=in_india(DAY))
        # The try began the day before; the money was taken today.
        PaymentAttempt.objects.filter(pk=extra.pk).update(created_at=in_india(YESTERDAY))
        refund(extra, '427.00')

        sales = self.sales()

        self.assertEqual(sales['current']['total_sales'], '427.00')
        self.assertEqual(sales['outside_sales'], {
            'paid': {'orders': 1, 'amount': '427.00'},
            'given_back': {'orders': 1, 'amount': '427.00'},
        })

    def test_a_refund_counts_on_the_day_it_is_made(self):
        order = make_paid_order(self.customer, paid=YESTERDAY)
        attempt = order.payment.attempts.get()
        refund(attempt, '100.10')
        refund(attempt, '20.00', status='REQUESTED')   # Razorpay has not confirmed it
        refund(attempt, '50.00', status='FAILED')

        sales = self.sales()

        self.assertEqual(sales['refunds'], {'orders': 1, 'amount': '100.10'})
        self.assertEqual(sales['current']['total_sales'], '-100.10')
        self.assertEqual(sales['current']['average_order'], '0.00')
        self.assertEqual(sales['previous']['total_sales'], '427.00')

    def test_cash_delivered_before_dates_were_kept_is_named_and_not_counted(self):
        make_cash_order(self.customer, status='DELIVERED')

        sales = self.sales()

        self.assertEqual(sales['undated_cash'], {'orders': 1, 'amount': '452.00'})
        self.assertEqual(sales['current']['total_sales'], '0.00')
        self.assertEqual(self.orders('CASH_UNDATED')['amount'], '452.00')

    def test_an_order_paid_online_and_changed_to_cash_later_counts_once(self):
        order = make_paid_order(self.customer)
        order.payment_method = 'COD'
        order.status, order.delivered_at = 'DELIVERED', in_india(DAY)
        order.save()

        self.assertEqual(self.sales()['current']['total_sales'], '427.00')

    def test_a_cash_order_changed_to_another_method_later_still_counts_as_cash(self):
        make_cash_order(self.customer, delivered=DAY, payment_method='UPI')

        self.assertEqual(self.by_type(self.sales())['CASH'], (1, '452.00'))

    def test_marking_an_order_delivered_makes_its_cash_a_sale(self):
        order = make_cash_order(self.customer, placed=YESTERDAY, status='SHIPPED')

        self.client.patch(f'/api/staff/orders/{order.id}/', {'status': 'DELIVERED'}, format='json')

        self.assertEqual(self.sales()['current']['total_sales'], '452.00')


class SalesPageTests(SalesTestCase):
    def fill_a_month(self):
        """Every payment type on several days, with refunds and odd paise."""
        for offset, method in enumerate(('upi', 'card', 'netbanking', 'wallet')):
            order = make_paid_order(
                self.customer, f'{100 + offset}.33', paid=DAY - timedelta(days=offset),
                method=method,
            )
            refund(order.payment.attempts.get(), '0.17', DAY - timedelta(days=offset // 2))
        make_cash_order(self.customer, '99.99', delivered=DAY)
        make_cash_order(self.customer, '49.01', delivered=DAY - timedelta(days=10))
        cancelled = make_paid_order(self.customer, '500.00', status='CANCELLED')
        refund(cancelled.payment.attempts.get(), '500.00')

    def test_payment_types_less_refunds_make_the_total_to_the_paisa(self):
        self.fill_a_month()

        for period, total in (
            # 100.33 + 124.99 cash - 0.34
            ('today', '224.98'),
            # + 101.33 + 102.33 - 0.34, Monday to Wednesday
            ('week', '428.30'),
            # + 103.33 + 74.01
            ('month', '605.64'),
        ):
            with self.subTest(period=period):
                sales = self.sales(period=period)
                types = sum(Decimal(row['amount']) for row in sales['payment_types'])
                self.assertEqual(sales['current']['total_sales'], total)
                self.assertEqual(types - Decimal(sales['refunds']['amount']), Decimal(total))
                bars = sum(Decimal(bar['amount']) for bar in sales['chart'])
                self.assertEqual(bars, Decimal(total))

    def test_online_sales_and_money_outside_sales_are_what_razorpay_took(self):
        self.fill_a_month()

        sales = self.sales(period='month')

        online = sum(
            Decimal(row['amount']) for row in sales['payment_types'] if row['type'] != 'CASH'
        )
        self.assertEqual(
            online + Decimal(sales['outside_sales']['paid']['amount']),
            Decimal('907.32'),   # 100.33 + 101.33 + 102.33 + 103.33 + 500.00
        )

    def test_the_orders_behind_each_number_add_up_to_it(self):
        self.fill_a_month()
        make_cash_order(self.customer, status='SHIPPED')

        month = {'first': DAY.replace(day=1), 'last': DAY}
        sales = self.sales(period='month')

        numbers = {
            'TOTAL': sales['current']['total_sales'],
            'REFUNDS': f"-{sales['refunds']['amount']}",
            'CASH_TO_COLLECT': sales['cash_to_collect']['amount'],
            'OUTSIDE_PAID': sales['outside_sales']['paid']['amount'],
            'OUTSIDE_GIVEN_BACK': f"-{sales['outside_sales']['given_back']['amount']}",
            **{row['type']: row['amount'] for row in sales['payment_types']},
        }
        for which, amount in numbers.items():
            with self.subTest(set=which):
                behind = self.orders(which, **month)
                self.assertEqual(behind['amount'], amount)
                rows = sum(Decimal(row['amount']) for row in behind['rows'])
                self.assertEqual(rows, Decimal(amount))
                self.assertEqual(behind['count'], len(behind['rows']))
        self.assertEqual(self.orders('ORDERS', **month)['count'], sales['current']['orders'])
        for row in sales['statuses']:
            with self.subTest(status=row['status']):
                self.assertEqual(self.orders(row['status'], **month)['count'], row['orders'])

    def test_a_row_says_which_order_who_when_and_how_much(self):
        order = make_paid_order(self.customer)

        [row] = self.orders('UPI')['rows']

        self.assertEqual(row, {
            'order': order.id, 'code': order.code, 'customer_name': 'Test Customer',
            'happened_at': '2026-06-17T06:30:00Z', 'kind': 'SALE', 'status': 'PENDING',
            'status_display': 'To pack', 'amount': '427.00',
        })

    def test_only_the_newest_500_rows_are_sent_and_the_count_says_so(self):
        for minute in range(3):
            make_paid_order(self.customer, '10.00', clock=f'10:0{minute}')

        with patch('staff.sales.MOST_ROWS', 2):
            behind = self.orders('TOTAL')

        self.assertEqual((behind['count'], behind['amount']), (3, '30.00'))
        self.assertEqual(
            [row['happened_at'] for row in behind['rows']],
            ['2026-06-17T04:32:00Z', '2026-06-17T04:31:00Z'],
        )

    def test_customers_and_how_many_of_them_are_new(self):
        make_cash_order(self.customer, placed=YESTERDAY)
        make_cash_order(self.customer)
        new = Customer.objects.create(phone='+919000000002')
        make_cash_order(new)
        make_cash_order(new)
        back = Customer.objects.create(phone='+919000000003')
        make_cash_order(back, placed=YESTERDAY, status='CANCELLED')
        make_cash_order(back)

        sales = self.sales()

        self.assertEqual(sales['current']['customers'], 3)
        self.assertEqual(sales['current']['new_customers'], 2)
        self.assertEqual(self.orders('CUSTOMERS')['count'], 4)
        self.assertEqual(self.orders('NEW_CUSTOMERS')['count'], 3)

    def test_the_average_is_the_total_shared_by_the_orders(self):
        for total in ('10.00', '10.00', '10.01'):
            make_paid_order(self.customer, total)

        self.assertEqual(self.sales()['current']['average_order'], '10.00')

    def test_a_refund_of_an_older_order_does_not_lower_the_average(self):
        old = make_paid_order(self.customer, '1000.00', paid=YESTERDAY)
        refund(old.payment.attempts.get(), '1000.00')
        make_paid_order(self.customer, '100.00')

        current = self.sales()['current']

        self.assertEqual((current['total_sales'], current['average_order']), ('-900.00', '100.00'))

    def test_a_period_without_sales_is_all_zeros_with_a_bar_for_each_day(self):
        sales = self.sales(period='week')

        self.assertEqual(sales['current'], {
            'first_day': '2026-06-15', 'last_day': '2026-06-17', 'total_sales': '0.00',
            'orders': 0, 'average_order': '0.00', 'gst': '0.00', 'customers': 0,
            'new_customers': 0,
        })
        self.assertEqual(sales['previous']['first_day'], '2026-06-08')
        self.assertEqual([bar['first_day'] for bar in sales['chart']],
                         ['2026-06-15', '2026-06-16', '2026-06-17'])
        self.assertEqual({bar['amount'] for bar in sales['chart']}, {'0.00'})

    def test_chosen_dates_by_month(self):
        make_paid_order(self.customer, '10.00', paid=date(2026, 5, 31))
        make_paid_order(self.customer, '20.00', paid=date(2026, 6, 1))

        sales = self.sales(
            period='custom', first_day='2026-05-01', last_day='2026-06-17', group='month',
        )

        self.assertEqual([bar['amount'] for bar in sales['chart']], ['10.00', '20.00'])
        self.assertEqual(sales['group'], 'month')

    def test_a_year_is_shown_by_month_unless_asked_otherwise(self):
        sales = self.sales(period='custom', first_day='2025-06-18', last_day='2026-06-17')

        self.assertEqual((sales['group'], len(sales['chart'])), ('month', 13))

    def test_impossible_dates_are_refused_with_a_reason(self):
        for query, errors in (
            ({'period': 'custom'}, {'first_day': ['Choose both dates.']}),
            ({'period': 'custom', 'first_day': '2026-06-02', 'last_day': '2026-06-01'},
             {'last_day': ['Must be on or after the first day.']}),
            ({'period': 'custom', 'first_day': '2025-01-01', 'last_day': '2026-06-01'},
             {'last_day': ['Choose at most 366 days.']}),
            ({'period': 'custom', 'first_day': '0001-01-01', 'last_day': '0001-01-01'},
             {'first_day': ['Choose dates from 2020 to 2100.']}),
            ({'period': 'custom', 'first_day': '9999-12-31', 'last_day': '9999-12-31'},
             {'first_day': ['Choose dates from 2020 to 2100.']}),
        ):
            with self.subTest(query=query):
                response = self.client.get('/api/staff/sales/', query)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), errors)

                if 'first_day' in query:
                    orders = self.client.get('/api/staff/sales/orders/', {**query, 'set': 'TOTAL'})
                    self.assertEqual((orders.status_code, orders.json()), (400, errors))

    def test_a_longer_period_asks_the_database_no_more_questions(self):
        self.fill_a_month()

        with self.assertNumQueries(14):   # one of them reads the staff token
            self.sales()
        with self.assertNumQueries(14):
            self.sales(period='custom', first_day='2025-06-18', last_day='2026-06-17')


class SalesAccessTests(SalesTestCase):
    PATHS = [
        '/api/staff/sales/?period=today',
        '/api/staff/sales/orders/?first_day=2026-06-17&last_day=2026-06-17&set=TOTAL',
    ]

    def test_only_staff_can_see_sales(self):
        AuthToken.objects.create(key='c' * 40, customer=self.customer)

        for path in self.PATHS:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {"c" * 40}')
        for path in self.PATHS:
            with self.subTest(path=path, who='customer'):
                self.assertEqual(self.client.get(path).status_code, 403)
        self.client.credentials()
        for path in self.PATHS:
            with self.subTest(path=path, who='visitor'):
                self.assertEqual(self.client.get(path).status_code, 401)
