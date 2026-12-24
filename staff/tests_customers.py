"""Staff look customers up and read one customer's record. Nothing here can change them."""

import json
from datetime import timedelta
from decimal import Decimal

from rest_framework.test import APITestCase

from accounts.models import AuthToken, ConsentRecord, Customer
from orders.models import Address, Order
from payments.testing import RazorpayTestCase

from .tests_sales import (
    DAY,
    YESTERDAY,
    SalesTestCase,
    capture,
    in_india,
    make_cash_order,
    make_order,
    make_paid_order,
    refund,
)

SEARCH = '/api/staff/customers/search/'


def make_customer(phone, name='', joined=DAY):
    customer = Customer.objects.create(phone=phone, name=name)
    Customer.objects.filter(pk=customer.pk).update(created_at=in_india(joined))
    return customer


class CustomerTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        Customer.objects.all().delete()
        self.asha = make_customer('+919845022319', 'Asha Rao', YESTERDAY)
        self.ravi = make_customer('+919900011122', 'Ravi Kumar')

    def search(self, search='', **query):
        response = self.client.post(SEARCH, {'search': search, **query}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()

    def names(self, search='', **query):
        return [row['name'] for row in self.search(search, **query)['results']]

    def details(self, customer):
        response = self.client.get(f'/api/staff/customers/{customer.id}/')
        self.assertEqual(response.status_code, 200, response.data)
        return response.json()


class CustomerSearchTests(CustomerTestCase):
    def test_a_phone_is_found_however_it_is_typed(self):
        for typed in ('9845022319', '+91 98450 22319', '098450-22319', '919845022319', '2319',
                      '+91 0 98450 22319', '98450.22319', '+91 98450'):
            with self.subTest(typed=typed):
                self.assertEqual(self.names(typed), ['Asha Rao'])

    def test_the_last_four_digits_find_a_phone_even_when_they_start_with_a_zero(self):
        make_customer('+919845020231', 'Zero')

        self.assertEqual(self.names('0231'), ['Zero'])

    def test_a_phone_stored_with_spaces_is_found(self):
        make_customer('98765 43210', 'Mina')

        self.assertEqual(self.names('9876543210'), ['Mina'])

    def test_a_part_of_a_name_or_an_order_number_finds_the_customer(self):
        order = make_cash_order(self.ravi)
        make_cash_order(self.ravi)

        self.assertEqual(self.names('asha'), ['Asha Rao'])
        self.assertEqual(self.names(order.code.lower()), ['Ravi Kumar'])
        self.assertEqual(self.names('VAJ-'), ['Ravi Kumar'])
        self.assertEqual(self.names('nobody'), [])
        self.assertEqual(self.names('X-9900'), [])   # not the 9900 in a phone

    def test_the_list_never_holds_a_full_phone_number(self):
        make_cash_order(self.asha)

        answer = self.search('9845022319')

        self.assertEqual(answer['results'][0]['phone_last4'], '2319')
        self.assertNotIn('22319', json.dumps(answer))
        self.assertNotIn('9000000001', json.dumps(answer))   # the phone on the order

    def test_a_row_sums_up_the_customer(self):
        make_cash_order(self.asha, placed=YESTERDAY, delivered=DAY)
        make_cash_order(self.asha, ship_city='Vizag')
        make_cash_order(self.asha, status='CANCELLED', ship_city='Elsewhere')

        [row] = self.search('asha')['results']

        self.assertEqual(row, {
            'id': self.asha.id, 'name': 'Asha Rao', 'phone_last4': '2319', 'city': 'Vizag',
            'joined_at': '2026-06-16T06:30:00Z', 'orders': 2, 'spent': '452.00',
            'last_order_at': '2026-06-17T06:30:00Z',
        })

    def test_a_customer_without_orders_has_none_and_spent_nothing(self):
        [row] = self.search('ravi')['results']

        self.assertEqual((row['orders'], row['spent'], row['last_order_at'], row['city']),
                         (0, '0.00', None, ''))

    def test_sorting(self):
        make_cash_order(self.asha, '100.00', delivered=DAY, placed=YESTERDAY)
        make_cash_order(self.ravi, '50.00', delivered=DAY)
        make_customer('+919000000009', 'New', DAY + timedelta(days=1))

        self.assertEqual(self.names(sort='NEWEST'), ['New', 'Ravi Kumar', 'Asha Rao'])
        self.assertEqual(self.names(sort='LAST_ORDER'), ['Ravi Kumar', 'Asha Rao', 'New'])
        self.assertEqual(self.names(sort='SPENT'), ['Asha Rao', 'Ravi Kumar', 'New'])

    def test_pages_hold_everyone_once(self):
        for number in range(43):
            make_customer(f'+9190000001{number:02d}', f'Customer {number}')

        newest_first = list(Customer.objects.order_by('-pk').values_list('pk', flat=True))

        for sort in ('SPENT', 'LAST_ORDER'):   # everyone ties, so the newest come first
            with self.subTest(sort=sort):
                pages = [self.search(sort=sort, page=page) for page in (1, 2, 3, 4)]
                self.assertEqual([len(page['results']) for page in pages], [20, 20, 5, 0])
                self.assertEqual({page['count'] for page in pages}, {45})
                seen = [row['id'] for page in pages for row in page['results']]
                self.assertEqual(seen, newest_first)

    def test_a_longer_list_asks_the_database_no_more_questions(self):
        for number in range(10):
            make_cash_order(make_customer(f'+9190000002{number:02d}'))

        with self.assertNumQueries(3):   # the staff token, the count and the page
            self.search()

    def test_a_page_or_an_order_that_does_not_exist_is_refused(self):
        for query in ({'page': 0}, {'sort': 'PHONE'}, {'search': 'x' * 121}):
            with self.subTest(query=query):
                response = self.client.post(SEARCH, query, format='json')
                self.assertEqual(response.status_code, 400)


class SpentTests(CustomerTestCase):
    def test_spent_leaves_out_what_was_not_kept(self):
        make_paid_order(self.asha, '100.10')
        half = make_paid_order(self.asha, '200.00')
        refund(half.payment.attempts.get(), '50.05')
        full = make_paid_order(self.asha, '300.00')
        refund(full.payment.attempts.get(), '300.00')
        make_paid_order(self.asha, '400.00', status='CANCELLED')
        make_order(self.asha, '500.00', payment_method='UPI',
                   payment_due_at=in_india(DAY, '13:00'))
        make_cash_order(self.asha, '600.00', status='SHIPPED')
        make_cash_order(self.asha, '10.00', status='DELIVERED')   # delivery date never kept
        twice = make_paid_order(self.asha, '1.00')
        refund(capture(twice.payment, '1.00'), '1.00')

        [row] = self.search('asha')['results']
        totals = self.details(self.asha)['totals']

        # 100.10 + 149.95 + 0 + 35.00 cash with its fee + 1.00
        self.assertEqual(row['spent'], '286.05')
        self.assertEqual(totals, {
            'orders': 6, 'spent': '286.05', 'cancelled_orders': 1, 'refunded': '351.05',
        })


class CustomerDetailTests(CustomerTestCase):
    def test_the_profile_has_the_full_phone_and_the_latest_answers(self):
        for purpose, granted in (('FULFILMENT', True), ('MARKETING', True), ('MARKETING', False)):
            ConsentRecord.objects.create(customer=self.asha, purpose=purpose, granted=granted)

        details = self.details(self.asha)

        self.assertEqual(details['phone'], '+919845022319')
        self.assertEqual(details['name'], 'Asha Rao')
        self.assertEqual(
            [(row['purpose_display'], row['granted']) for row in details['consents']],
            [('Order fulfilment', True), ('Marketing messages', False)],
        )

    def test_saved_addresses_and_each_order_address_once(self):
        Address.objects.create(
            customer=self.asha, name='Asha', phone='+919845022319', line='Home', city='Vizag',
            pincode='530001', state='AP',
        )
        make_cash_order(self.asha)
        make_cash_order(self.asha)
        make_cash_order(self.asha, ship_line='2 Other Street')

        details = self.details(self.asha)

        self.assertEqual([row['line'] for row in details['saved_addresses']], ['Home'])
        self.assertEqual(
            sorted(row['line'] for row in details['order_addresses']),
            ['1 Test Street', '2 Other Street'],
        )

    def test_every_order_newest_first_with_what_was_charged_and_paid(self):
        paid = make_paid_order(self.asha, '100.00', placed=YESTERDAY)
        cash = make_cash_order(self.asha, '100.00')

        orders = self.details(self.asha)['orders']

        self.assertEqual(orders, [
            {'id': cash.id, 'code': cash.code, 'created_at': '2026-06-17T06:30:00Z',
             'amount': '125.00', 'payment_method_display': 'Cash on delivery', 'payment_display': 'To collect',
             'status': 'PENDING', 'status_display': 'To pack'},
            {'id': paid.id, 'code': paid.code, 'created_at': '2026-06-16T06:30:00Z',
             'amount': '100.00', 'payment_method_display': 'UPI', 'payment_display': 'Paid',
             'status': 'PENDING', 'status_display': 'To pack'},
        ])

    def test_each_order_says_where_its_money_is(self):
        make_cash_order(self.asha, delivered=DAY, ship_line='Paid')
        make_order(self.asha, payment_method='UPI', payment_due_at=in_india(DAY, '13:00'),
                   ship_line='Not paid')
        make_cash_order(self.asha, status='CANCELLED', ship_line='Not charged')
        full = make_paid_order(self.asha, '100.00', status='CANCELLED', ship_line='Refunded')
        refund(full.payment.attempts.get(), '60.00')
        refund(full.payment.attempts.get(), '40.00')
        part = make_paid_order(self.asha, '100.00', ship_line='Paid, partly refunded')
        refund(part.payment.attempts.get(), '99.99')
        twice = make_paid_order(self.asha, '100.00', ship_line='Paid')
        refund(capture(twice.payment, '100.00'), '100.00')
        asked = make_paid_order(self.asha, '100.00', ship_line='Paid')
        refund(asked.payment.attempts.get(), '100.00', status='REQUESTED')

        expected = dict(Order.objects.values_list('pk', 'ship_line'))
        shown = {row['id']: row['payment_display'] for row in self.details(self.asha)['orders']}

        self.assertEqual(shown, expected)

    def test_an_unpaid_order_is_waiting(self):
        make_order(self.asha, payment_method='UPI', payment_due_at=in_india(DAY, '13:00'))

        [order] = self.details(self.asha)['orders']

        self.assertEqual(order['status_display'], 'Awaiting payment')

    def test_another_customers_facts_are_not_mixed_in(self):
        make_cash_order(self.ravi, delivered=DAY)
        make_cash_order(self.ravi, status='CANCELLED')
        refund(make_paid_order(self.ravi).payment.attempts.get(), '10.00')
        ConsentRecord.objects.create(customer=self.ravi, purpose='MARKETING', granted=True)
        Address.objects.create(
            customer=self.ravi, name='Ravi', phone='+919900011122', line='Home', city='Vizag',
            pincode='530001', state='AP',
        )

        details = self.details(self.asha)

        for part in ('orders', 'saved_addresses', 'order_addresses', 'consents'):
            with self.subTest(part=part):
                self.assertEqual(details[part], [])
        self.assertEqual(details['totals'], {
            'orders': 0, 'spent': '0.00', 'cancelled_orders': 0, 'refunded': '0.00',
        })

    def test_more_orders_ask_the_database_no_more_questions(self):
        make_cash_order(self.asha)
        with self.assertNumQueries(7):
            self.details(self.asha)
        for _ in range(5):
            make_paid_order(self.asha)
        with self.assertNumQueries(7):
            self.details(self.asha)

    def test_an_unknown_customer_is_not_found(self):
        self.assertEqual(self.client.get('/api/staff/customers/99999/').status_code, 404)


class CustomerAccessTests(CustomerTestCase):
    def test_only_staff_may_look_and_nobody_may_change(self):
        one = f'/api/staff/customers/{self.asha.id}/'
        for method in ('put', 'patch', 'delete', 'post'):
            with self.subTest(method=method):
                refused = getattr(self.client, method)(one, {'name': 'X'}, format='json')
                self.assertEqual(refused.status_code, 405)
        self.asha.refresh_from_db()
        self.assertEqual(self.asha.name, 'Asha Rao')

        AuthToken.objects.create(key='c' * 40, customer=self.asha)
        for token, code in (('c' * 40, 403), (None, 401)):
            self.client.credentials(**({'HTTP_AUTHORIZATION': f'Token {token}'} if token else {}))
            with self.subTest(code=code):
                self.assertEqual(self.client.get(one).status_code, code)
                self.assertEqual(self.client.post(SEARCH, {}, format='json').status_code, code)


class NameFromFirstOrderTests(RazorpayTestCase, APITestCase):
    def test_the_first_order_names_the_customer(self):
        other = Customer.objects.create(phone='+919000000002')

        self.place_order()

        self.customer.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((self.customer.name, other.name), ('Test Customer', ''))

    def test_a_name_that_is_there_stays(self):
        Customer.objects.filter(pk=self.customer.pk).update(name='Asha Rao')

        self.place_order(method='COD')

        self.customer.refresh_from_db()
        self.assertEqual(self.customer.name, 'Asha Rao')

    def test_an_order_that_is_refused_names_nobody(self):
        response = self.client.post('/api/orders/', {
            'items': [{'variant': self.variant.id, 'quantity': 999}],
            'address': {
                'name': 'Test Customer', 'phone': '+919000000001', 'line': '1 Test Street',
                'city': 'Anakapalli', 'pincode': '531001', 'state': 'Andhra Pradesh',
            },
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.name, '')
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(self.stock.quantity, Decimal('10'))
