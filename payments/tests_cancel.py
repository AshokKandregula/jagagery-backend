"""A customer cancels an order: who may, what comes back, and that it happens once."""

from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone
from razorpay.errors import BadRequestError, ServerError

from accounts.models import AuthToken, Customer
from orders.models import Cancellation, Order

from .ledger import release_unpaid_order
from .models import PaymentRefund
from .testing import RazorpayTestCase


class CustomerCancelTests(RazorpayTestCase):
    def path(self, order):
        return f'/api/orders/{order.id}/cancellation/'

    def look(self, order):
        response = self.client.get(self.path(order))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def cancel(self, order, reason='CHANGED_MIND'):
        return self.client.post(self.path(order), {'reason': reason}, format='json')

    def packs(self):
        self.stock.refresh_from_db()
        return self.stock.quantity

    def sent_back(self):
        return [refund['amount'] for refund in self.razorpay.refunds.values()]

    def status_of(self, order):
        order.refresh_from_db()
        return order.status

    def test_before_confirming_the_customer_sees_the_whole_amount_and_the_reasons(self):
        seen = self.look(self.place_paid_order())
        self.assertEqual(
            {key: seen[key] for key in ('can_cancel', 'refund_amount', 'refund_state', 'cancelled_at')},
            {'can_cancel': True, 'refund_amount': '427.00', 'refund_state': None, 'cancelled_at': None},
        )
        self.assertEqual(
            [reason['code'] for reason in seen['reasons']],
            ['CHANGED_MIND', 'ORDERED_BY_MISTAKE', 'WRONG_DETAILS', 'TOO_SLOW', 'OTHER'],
        )

    def test_a_paid_order_goes_back_in_full_with_its_stock(self):
        order = self.place_paid_order()
        self.assertEqual(self.packs(), 8)
        answer = self.cancel(order)
        self.assertEqual(answer.status_code, 200, answer.data)
        self.assertEqual(self.status_of(order), 'CANCELLED')
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))
        order.payment.refresh_from_db()
        self.assertEqual(order.payment.status, 'PAID')   # it was; the refund says the rest
        seen = answer.json()
        self.assertEqual(
            (seen['can_cancel'], seen['refund_amount'], seen['refund_state'], seen['refund_state_display'],
             seen['cancelled_text'], seen['reasons']),
            (False, '427.00', 'ON_ITS_WAY', 'On its way', 'Cancelled by you', []),
        )
        self.assertIsNotNone(seen['cancelled_at'])
        self.assertEqual(self.look(order), seen)

    def test_the_record_says_who_and_why(self):
        order = self.place_order(method='COD')
        self.cancel(order, 'TOO_SLOW')
        record = Cancellation.objects.get()
        self.assertEqual(
            (record.order, record.cancelled_by, record.reason, record.staff),
            (order, 'CUSTOMER', 'TOO_SLOW', None),
        )

    def test_pressing_cancel_twice_refunds_once_and_returns_the_stock_once(self):
        order = self.place_paid_order()
        first = self.cancel(order).json()
        again = self.cancel(order, 'OTHER')
        self.assertEqual((again.status_code, again.json()), (200, first))
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))
        self.assertEqual(PaymentRefund.objects.count(), 1)
        self.assertEqual(Cancellation.objects.get().reason, 'CHANGED_MIND')

    def test_the_refund_state_follows_the_bank(self):
        order = self.place_paid_order()
        self.cancel(order)
        [key] = self.razorpay.refunds
        self.deliver('refund.processed', self.razorpay.finish_refund(key))
        self.assertEqual(self.look(order)['refund_state'], 'SENT_BACK')

    def test_an_unpaid_online_order_returns_its_stock_and_can_no_longer_be_paid(self):
        order = self.place_order()
        self.start(order)
        self.assertEqual(self.look(order)['refund_amount'], '0.00')
        self.assertEqual(self.cancel(order).json()['refund_state'], 'NOTHING_TO_REFUND')
        self.assertEqual((self.status_of(order), order.payment_due_at), ('CANCELLED', None))
        self.assertEqual((self.sent_back(), self.packs()), ([], 10))
        self.assertEqual(self.start(order).status_code, 400)

    def test_cash_on_delivery_has_nothing_to_refund(self):
        order = self.place_order(method='COD')
        self.start(order)
        self.assertEqual(self.look(order)['refund_amount'], '0.00')
        self.assertEqual(self.cancel(order).json()['refund_state'], 'NOTHING_TO_REFUND')
        self.assertEqual((self.sent_back(), self.packs()), ([], 10))

    def test_only_what_was_not_refunded_yet_goes_back(self):
        order = self.place_paid_order()
        PaymentRefund.objects.create(
            attempt=order.payment.attempts.get(), idempotency_key='part-refund-1',
            status='PROCESSED', amount_paise=10000,
        )
        self.assertEqual(self.look(order)['refund_amount'], '327.00')
        self.cancel(order)
        self.assertEqual(self.sent_back(), [32700])

    def test_a_refund_that_failed_before_is_part_of_what_goes_back(self):
        order = self.place_paid_order()
        PaymentRefund.objects.create(
            attempt=order.payment.attempts.get(), idempotency_key='part-refund-1',
            status='FAILED', amount_paise=10000,
        )
        self.assertEqual(self.look(order)['refund_amount'], '427.00')
        self.cancel(order)
        self.assertEqual(self.sent_back(), [42700])

    def test_an_order_cancelled_before_this_was_recorded_says_only_that(self):
        order = self.place_order(method='COD')
        Order.objects.update(status='CANCELLED')
        seen = self.look(order)
        self.assertEqual((seen['cancelled_text'], seen['cancelled_at']), ('Cancelled', None))

    def test_an_order_paid_twice_gets_both_payments_back(self):
        order = self.place_paid_order()
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', 'pay_2')})
        self.assertEqual(self.look(order)['refund_amount'], '854.00')
        self.cancel(order)
        self.assertEqual(self.sent_back(), [42700, 42700])
        self.assertEqual(
            {refund['payment_id'] for refund in self.razorpay.refunds.values()}, {'pay_1', 'pay_2'},
        )

    def test_an_order_the_mill_has_packed_is_refused_and_keeps_its_money_and_stock(self):
        order = self.place_paid_order()
        for status in ('PACKED', 'SHIPPED', 'DELIVERED'):
            Order.objects.filter(pk=order.pk).update(status=status)
            self.assertFalse(self.look(order)['can_cancel'])
            refused = self.cancel(order)
            self.assertEqual(refused.status_code, 400)
            self.assertIn(f'This order is {status.lower()}', refused.json()['detail'])
            self.assertEqual(self.status_of(order), status)
        self.assertEqual((self.sent_back(), self.packs()), ([], 8))
        self.assertFalse(Cancellation.objects.exists())

    def test_nobody_else_can_look_at_it_or_cancel_it(self):
        order = self.place_paid_order()
        other = Customer.objects.create(phone='+919000000002')
        AuthToken.objects.create(key='d' * 40, customer=other)
        self.sign_in('d' * 40)
        self.assertEqual(self.client.get(self.path(order)).status_code, 404)
        self.assertEqual(self.cancel(order).status_code, 404)
        self.client.credentials()
        self.assertEqual(self.client.get(self.path(order)).status_code, 401)
        self.assertEqual(self.cancel(order).status_code, 401)
        self.assertEqual(self.status_of(order), 'PENDING')
        self.assertEqual(self.sent_back(), [])

    def test_a_missing_reason_or_one_of_the_mill_is_refused(self):
        order = self.place_order(method='COD')
        for body in ({}, {'reason': ''}, {'reason': 'OUT_OF_STOCK'}, {'reason': 'NOT_PAID'}):
            response = self.client.post(self.path(order), body, format='json')
            self.assertEqual(response.status_code, 400, body)
            self.assertIn('reason', response.json())
        self.assertEqual(self.status_of(order), 'PENDING')

    def test_no_answer_from_razorpay_leaves_the_order_cancelled_and_the_refund_to_come(self):
        order = self.place_paid_order()
        self.razorpay.error = ServerError('timeout')
        answer = self.cancel(order)
        self.assertEqual((answer.status_code, answer.json()['refund_state']), (200, 'BEING_ARRANGED'))
        self.assertEqual((self.status_of(order), self.packs()), ('CANCELLED', 10))
        self.assertEqual(PaymentRefund.objects.get().status, 'REQUESTED')

    def test_a_refund_razorpay_refuses_leaves_the_order_cancelled(self):
        order = self.place_paid_order()
        with patch.object(self.razorpay.payment, 'refund', side_effect=BadRequestError('No balance')):
            answer = self.cancel(order)
        self.assertEqual(answer.json()['refund_state'], 'BEING_ARRANGED')
        self.assertEqual((self.status_of(order), self.packs()), ('CANCELLED', 10))
        self.assertEqual(PaymentRefund.objects.get().status, 'FAILED')

    def test_money_a_bank_still_holds_is_announced_and_goes_back_when_it_arrives(self):
        order = self.place_order()
        self.start(order)
        held = self.razorpay.pay('order_1', status='authorized', captured=False)
        self.deliver('payment.authorized', {'payment': held}, 'evt_1')
        self.assertEqual(self.look(order)['refund_amount'], '427.00')
        self.assertEqual(self.cancel(order).json()['refund_state'], 'BEING_ARRANGED')
        self.assertEqual(self.sent_back(), [])
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1')}, 'evt_2')
        self.assertEqual(self.sent_back(), [42700])
        self.assertEqual(self.look(order)['refund_state'], 'ON_ITS_WAY')

    def test_a_payment_nobody_reported_yet_is_found_and_goes_back(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.pay('order_1')
        answer = self.cancel(order).json()
        self.assertEqual((answer['refund_amount'], answer['refund_state']), ('427.00', 'ON_ITS_WAY'))
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))

    def test_an_unpaid_order_can_be_cancelled_while_razorpay_does_not_answer(self):
        order = self.place_order()
        self.start(order)
        self.razorpay.error = ServerError('down')
        self.assertEqual(self.cancel(order).status_code, 200)
        self.assertEqual((self.status_of(order), self.packs()), ('CANCELLED', 10))

    def test_a_payment_the_customer_finishes_after_cancelling_goes_back(self):
        order = self.place_order()
        payment_id = self.start(order).data['id']
        self.cancel(order)
        self.razorpay.pay('order_1')
        self.assertEqual(self.confirm(payment_id).status_code, 200)
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))
        self.assertEqual(self.status_of(order), 'CANCELLED')

    def test_an_order_that_was_not_paid_in_time_says_so(self):
        order = self.place_order()
        Order.objects.update(payment_due_at=timezone.now() - timedelta(hours=1))
        self.assertTrue(release_unpaid_order(order.pk))
        seen = self.look(order)
        self.assertEqual(seen['cancelled_text'], 'Cancelled because it was not paid in time')
        self.assertEqual(seen['refund_state'], 'NOTHING_TO_REFUND')
