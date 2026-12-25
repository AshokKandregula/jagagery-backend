"""The mill cancels an order with a reason, and puts right a refund that did not work."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.utils import timezone
from razorpay.errors import BadRequestError, ServerError

from orders.models import Cancellation, Order
from payments.models import PaymentRefund
from payments.testing import RazorpayTestCase


class StaffCancelTestCase(RazorpayTestCase):
    """A signed-in member of staff and one paid order. Holds no tests itself."""

    def setUp(self):
        super().setUp()
        get_user_model().objects.create_user(
            username='mill', password='pw', first_name='Test Staff', is_staff=True,
        )
        self.order = self.place_paid_order()
        self.client.credentials()
        login = self.client.post(
            '/api/staff/auth/login/', {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.staff_token = login.data['token']
        self.sign_in(self.staff_token)

    def cancel(self, order=None, **body):
        order = order or self.order
        return self.client.post(
            f'/api/staff/orders/{order.id}/cancel/', {'reason': 'OUT_OF_STOCK', **body}, format='json',
        )

    def refund(self, key='refund-key-1', **body):
        return self.client.post(
            f'/api/staff/orders/{self.order.id}/refund/', {'request_key': key, **body}, format='json',
        )

    def retry(self):
        return self.client.post(f'/api/staff/orders/{self.order.id}/retry-refund/')

    def read(self):
        return self.client.get(f'/api/staff/orders/{self.order.id}/').json()

    def packs(self):
        self.stock.refresh_from_db()
        return self.stock.quantity

    def sent_back(self):
        return [refund['amount'] for refund in self.razorpay.refunds.values()]

    def alerts(self):
        alerts = self.client.get('/api/staff/dashboard/').data['alerts']
        return [row['message'] for row in alerts if row['kind'] == 'PAYMENT']

    def let_a_minute_pass(self):
        PaymentRefund.objects.update(updated_at=timezone.now() - timedelta(minutes=1))

    def razorpay_refuses(self):
        return patch.object(self.razorpay.payment, 'refund', side_effect=BadRequestError('No balance'))

    def reconcile(self):
        out = StringIO()
        call_command('reconcile_payments', stdout=out)
        return out.getvalue()


class StaffCancelTests(StaffCancelTestCase):
    def test_the_mill_cancels_with_a_reason_and_sees_who_when_and_why(self):
        answer = self.cancel(note='The lot was wet')
        self.assertEqual(answer.status_code, 200, answer.data)
        seen = answer.json()
        self.assertEqual(
            (seen['status'], seen['refund_state'], seen['refund_due']), ('CANCELLED', 'ON_ITS_WAY', '0.00'),
        )
        record = dict(seen['cancellation'])
        self.assertIsNotNone(record.pop('cancelled_at'))
        self.assertEqual(record, {
            'cancelled_by': 'MILL', 'cancelled_by_display': 'The mill', 'staff_name': 'Test Staff',
            'reason': 'OUT_OF_STOCK', 'reason_display': 'Not enough stock', 'note': 'The lot was wet',
        })
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))
        self.assertEqual(self.read(), seen)

    def test_a_packed_order_can_still_be_cancelled_a_shipped_one_cannot(self):
        Order.objects.update(status='PACKED')
        self.assertEqual(self.cancel().status_code, 200)
        shipped = self.order
        Cancellation.objects.all().delete()
        for status in ('SHIPPED', 'DELIVERED'):
            Order.objects.filter(pk=shipped.pk).update(status=status)
            refused = self.cancel()
            self.assertEqual(refused.status_code, 400)
            self.assertIn(status.lower(), refused.json()['detail'])
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))

    def test_cancelling_twice_refunds_once(self):
        self.cancel()
        self.assertEqual(self.cancel(reason='OTHER', note='Again').status_code, 200)
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))
        self.assertEqual(self.read()['cancellation']['reason'], 'OUT_OF_STOCK')

    def test_an_order_of_a_customer_who_did_not_pay_yet_can_be_cancelled(self):
        self.sign_in()
        unpaid = self.place_order()
        self.sign_in(self.staff_token)
        seen = self.cancel(unpaid).json()
        self.assertEqual((seen['status'], seen['refund_state']), ('CANCELLED', 'NOTHING_TO_REFUND'))
        self.assertEqual((self.sent_back(), self.packs()), ([], 8))

    def test_a_reason_is_needed_and_another_reason_needs_words(self):
        for body in ({'reason': ''}, {'reason': 'CHANGED_MIND'}, {'reason': 'REFUNDED'}):
            self.assertIn('reason', self.cancel(**body).json())
        self.assertIn('note', self.cancel(reason='OTHER', note=' ').json())
        self.assertIn('note', self.cancel(note='x' * 201).json())
        self.assertEqual(self.read()['status'], 'PENDING')

    def test_only_staff_can_cancel_or_retry_here(self):
        self.sign_in()
        self.assertEqual((self.cancel().status_code, self.retry().status_code), (403, 403))
        self.client.credentials()
        self.assertEqual((self.cancel().status_code, self.retry().status_code), (401, 401))
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, 'PENDING')

    def test_the_status_change_of_the_console_in_use_refunds_too(self):
        path = f'/api/staff/orders/{self.order.id}/'
        for _ in range(2):
            answer = self.client.patch(path, {'status': 'CANCELLED'}, format='json')
            self.assertEqual((answer.status_code, answer.json()['status']), (200, 'CANCELLED'))
        self.assertEqual((self.sent_back(), self.packs()), ([42700], 10))
        self.assertEqual(self.read()['cancellation']['reason_display'], 'No reason given')

    def test_a_customers_own_cancel_is_shown_to_the_mill(self):
        self.sign_in()
        self.client.post(
            f'/api/orders/{self.order.id}/cancellation/', {'reason': 'TOO_SLOW'}, format='json',
        )
        self.sign_in(self.staff_token)
        record = self.read()['cancellation']
        self.assertEqual(
            (record['cancelled_by'], record['staff_name'], record['reason_display']),
            ('CUSTOMER', '', 'It takes too long'),
        )

    def test_the_customer_never_sees_the_mills_note(self):
        self.cancel(note='Rude on the phone')
        self.sign_in()
        for path in ('', 'cancellation/', 'payment/'):
            shown = self.client.get(f'/api/orders/{self.order.id}/{path}').content.decode()
            self.assertNotIn('Rude', shown)
            self.assertNotIn('Test Staff', shown)
        self.assertIn('Cancelled by the mill', self.client.get(
            f'/api/orders/{self.order.id}/cancellation/',
        ).json()['cancelled_text'])

    def test_the_number_of_queries_does_not_grow_with_the_list(self):
        self.cancel()
        with self.assertNumQueries(8):
            self.client.get('/api/staff/orders/')
        self.sign_in()
        for _ in range(3):
            self.place_order(method='COD', quantity=1)
        self.sign_in(self.staff_token)
        for order in Order.objects.filter(payment_method='COD'):
            self.cancel(order)
        with self.assertNumQueries(8):
            self.client.get('/api/staff/orders/')


class RefundThatDidNotWorkTests(StaffCancelTestCase):
    def test_a_refused_refund_is_shown_and_staff_can_try_again(self):
        with self.razorpay_refuses():
            seen = self.cancel().json()
        self.assertEqual(
            (seen['status'], seen['refund_state'], seen['refund_due']),
            ('CANCELLED', 'BEING_ARRANGED', '427.00'),
        )
        self.assertEqual(self.alerts(), [
            f'{self.order.code} had a refund fail: ₹427.00 has not gone back to the customer',
        ])
        again = self.retry()
        self.assertEqual((again.status_code, again.json()['refund_state']), (200, 'ON_ITS_WAY'))
        self.assertEqual((self.sent_back(), self.alerts()), ([42700], []))
        self.retry()
        self.assertEqual(self.sent_back(), [42700])

    def test_a_refund_without_an_answer_is_sent_again_with_the_same_key(self):
        self.razorpay.loses_answers = True
        self.assertEqual(self.cancel().json()['refund_due'], '427.00')
        self.assertIn('has not confirmed', self.alerts()[0])
        self.razorpay.loses_answers = False
        self.let_a_minute_pass()
        self.assertEqual(self.retry().json()['refund_due'], '0.00')
        self.assertEqual(self.sent_back(), [42700])
        self.assertEqual(PaymentRefund.objects.count(), 1)

    def test_a_refund_that_is_being_sent_right_now_is_not_sent_again(self):
        self.razorpay.error = ServerError('timeout')
        self.cancel()
        self.razorpay.error = None
        self.assertEqual(self.retry().json()['refund_due'], '427.00')
        self.assertEqual(self.sent_back(), [])

    def test_a_repeat_razorpay_refuses_keeps_the_refund_open_and_is_not_repeated_at_once(self):
        self.razorpay.error = ServerError('timeout')
        self.cancel()
        self.razorpay.error = None
        self.let_a_minute_pass()
        with self.razorpay_refuses() as send:
            self.assertEqual(self.retry().json()['refund_due'], '427.00')
            self.retry()
        send.assert_called_once()
        # The first try may still be under way, so its amount stays reserved.
        self.assertEqual(PaymentRefund.objects.get().status, 'REQUESTED')

    def test_a_cancel_also_tries_again_what_failed_before_it(self):
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', 'pay_2')})
        self.sign_in(self.staff_token)
        with self.razorpay_refuses():
            self.assertEqual(self.refund().status_code, 400)
        self.cancel()
        self.assertEqual(self.sent_back(), [42700, 42700])

    def test_money_a_bank_still_holds_is_no_refund_staff_could_send(self):
        self.sign_in()
        self.order = self.place_order()
        self.start(self.order)
        self.razorpay.pay('order_2', 'pay_2', status='authorized', captured=False)
        self.sign_in(self.staff_token)
        seen = self.cancel().json()
        self.assertEqual((seen['refund_state'], seen['refund_due']), ('BEING_ARRANGED', '0.00'))

    def test_a_refund_the_bank_returned_later_can_be_made_again(self):
        self.cancel()
        [key] = self.razorpay.refunds
        self.deliver('refund.failed', self.razorpay.finish_refund(key, 'failed'))
        self.sign_in(self.staff_token)
        self.assertEqual(self.read()['refund_due'], '427.00')
        self.assertEqual(self.retry().json()['refund_state'], 'ON_ITS_WAY')
        self.assertEqual(self.sent_back(), [42700, 42700])

    def test_an_order_that_is_not_cancelled_has_no_refund_to_retry(self):
        self.assertEqual(self.retry().status_code, 400)
        self.assertEqual((self.read()['refund_due'], self.sent_back()), ('0.00', []))

    def test_a_refused_refund_of_an_order_switched_to_cash_can_be_tried_again(self):
        self.sign_in()
        self.order = self.place_order()
        self.start(self.order)
        self.client.post(f'/api/orders/{self.order.id}/cash-on-delivery/')
        with self.razorpay_refuses():
            self.deliver('order.paid', {'payment': self.razorpay.pay('order_2', 'pay_2')})
        self.sign_in(self.staff_token)
        seen = self.read()
        self.assertEqual((seen['status'], seen['refund_due']), ('PENDING', '427.00'))
        answer = self.retry().json()
        self.assertEqual((answer['refund_due'], answer['refund_state']), ('0.00', 'ON_ITS_WAY'))
        self.assertEqual(self.sent_back(), [42700])

    def test_a_plain_cash_order_has_no_refund_state(self):
        self.sign_in()
        self.order = self.place_order(method='COD')
        self.start(self.order)
        self.sign_in(self.staff_token)
        self.assertEqual((self.read()['refund_state'], self.read()['refund_due']), (None, '0.00'))

    def test_no_alert_when_the_money_already_went_back_another_way(self):
        # Refunded in Razorpay's dashboard; its report is late, so our own refund is refused.
        self.razorpay.refunds['by-hand'] = {
            'id': 'rfnd_9', 'payment_id': 'pay_1', 'amount': 42700, 'status': 'processed',
        }
        with self.razorpay_refuses():
            seen = self.cancel().json()
        self.assertEqual((seen['refund_state'], seen['refund_due']), ('SENT_BACK', '0.00'))
        self.assertEqual(self.alerts(), [])

    def test_reconcile_sends_a_refund_without_an_answer_again_by_itself(self):
        self.razorpay.error = ServerError('timeout')
        self.cancel()
        self.let_a_minute_pass()
        with self.assertRaises(CommandError):
            self.reconcile()
        self.razorpay.error = None
        self.let_a_minute_pass()
        self.assertNotIn(self.order.code, self.reconcile())
        self.assertEqual(self.sent_back(), [42700])

    def never_sent_for_days(self):
        """The server stopped right after the cancel."""
        with patch('payments.cancel.send_refunds'):
            self.cancel()
        long_ago = timezone.now() - timedelta(days=3)
        PaymentRefund.objects.update(created_at=long_ago, updated_at=long_ago)

    def test_a_refund_that_was_never_sent_is_sent_even_after_days(self):
        self.never_sent_for_days()
        self.reconcile()
        self.assertEqual(self.sent_back(), [42700])
        self.assertEqual(self.read()['refund_state'], 'ON_ITS_WAY')

    def test_a_repeat_looks_first_whether_the_refund_was_made(self):
        self.razorpay.loses_answers = True
        self.cancel()
        self.razorpay.loses_answers = False
        self.let_a_minute_pass()
        with patch.object(self.razorpay.payment, 'refund') as send:
            self.assertEqual(self.retry().json()['refund_state'], 'ON_ITS_WAY')
        send.assert_not_called()

    def test_reconcile_reports_a_refund_it_could_not_send(self):
        with patch('payments.cancel.send_refunds'):
            self.cancel()
        self.let_a_minute_pass()
        with patch.object(self.razorpay.payment, 'refund', side_effect=ServerError('down')):
            with self.assertRaisesMessage(CommandError, self.order.code):
                self.reconcile()

    def test_an_old_refund_is_not_closed_because_of_one_more_lost_answer(self):
        self.never_sent_for_days()
        with patch.object(self.razorpay.payment, 'refund', side_effect=ServerError('down')):
            with self.assertRaises(CommandError):
                self.reconcile()
        self.assertEqual(PaymentRefund.objects.get().status, 'REQUESTED')
        self.let_a_minute_pass()
        self.reconcile()
        self.assertEqual((self.sent_back(), self.alerts()), ([42700], []))

    def test_an_old_refund_razorpay_refuses_is_closed_for_staff_to_decide(self):
        self.never_sent_for_days()
        with self.razorpay_refuses():
            self.assertIn('had a refund fail', self.reconcile())
        self.assertEqual(PaymentRefund.objects.get().status, 'FAILED')
        self.assertEqual(self.retry().json()['refund_state'], 'ON_ITS_WAY')

    def test_reconcile_leaves_a_refused_refund_to_staff(self):
        with self.razorpay_refuses():
            self.cancel()
        for _ in range(2):
            self.assertIn('had a refund fail', self.reconcile())
        self.assertEqual((self.sent_back(), PaymentRefund.objects.count()), ([], 1))

    def test_an_order_cancelled_before_this_was_recorded_is_left_to_staff(self):
        Order.objects.update(status='CANCELLED')
        self.assertIn('needs a refund of ₹427.00', self.reconcile())
        self.assertEqual((self.read()['cancellation'], self.sent_back()), (None, []))
        self.assertEqual(self.retry().json()['refund_state'], 'ON_ITS_WAY')


class RefundedInFullTests(StaffCancelTestCase):
    def test_a_full_refund_cancels_the_order_and_returns_its_stock_once(self):
        self.assertEqual(self.refund(reason='Broken in the mill').status_code, 201)
        record = self.read()['cancellation']
        self.assertEqual(
            (record['cancelled_by'], record['staff_name'], record['reason'], record['note']),
            ('MILL', 'Test Staff', 'REFUNDED', 'Broken in the mill'),
        )
        self.assertEqual(self.packs(), 10)
        self.sign_in()
        shown = self.client.get(f'/api/orders/{self.order.id}/cancellation/').json()
        self.assertEqual(shown['cancelled_text'], 'Cancelled because it was refunded in full')
        [key] = self.razorpay.refunds
        self.deliver('refund.processed', self.razorpay.finish_refund(key))
        self.assertEqual(self.packs(), 10)

    def test_an_order_paid_twice_goes_on_with_the_other_payment(self):
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', 'pay_2')}, 'evt_1')
        self.razorpay.refunds['by-hand'] = {
            'id': 'rfnd_9', 'payment_id': 'pay_1', 'amount': 42700, 'status': 'pending',
        }
        self.deliver('refund.processed', self.razorpay.finish_refund('by-hand'), 'evt_2')
        self.sign_in(self.staff_token)
        self.assertEqual((self.read()['status'], self.packs()), ('PENDING', 8))
        self.assertEqual((self.sent_back(), self.alerts()), ([42700], []))
        self.order.payment.refresh_from_db()
        self.assertEqual(self.order.payment.provider_ref, 'pay_2')

    def pay_twice(self):
        self.deliver('payment.captured', {'payment': self.razorpay.pay('order_1', 'pay_2')}, 'evt_1')
        self.sign_in(self.staff_token)

    def refund_at_razorpay(self, payment_id, status='pending'):
        self.razorpay.refunds['by-hand'] = {
            'id': 'rfnd_9', 'payment_id': payment_id, 'amount': 42700, 'status': status,
        }

    def test_an_old_failure_of_the_payment_that_took_over_is_no_debt(self):
        self.pay_twice()
        with self.razorpay_refuses():
            self.assertEqual(self.refund().status_code, 400)
        self.refund_at_razorpay('pay_1')
        self.deliver('refund.processed', self.razorpay.finish_refund('by-hand'), 'evt_2')
        self.sign_in(self.staff_token)
        self.assertEqual((self.read()['status'], self.alerts()), ('PENDING', []))
        # Its own refund that fails from now on is one.
        self.refund('refund-key-2', amount='100.00')
        self.deliver('refund.failed', self.razorpay.finish_refund('refund-key-2', 'failed'), 'evt_3')
        self.sign_in(self.staff_token)
        self.assertEqual(self.alerts(), [
            f'{self.order.code} had a refund fail: ₹100.00 has not gone back to the customer',
        ])

    def test_no_alert_for_an_extra_payment_already_given_back_at_razorpay(self):
        self.pay_twice()
        self.refund_at_razorpay('pay_2', 'processed')   # its report is late
        with self.razorpay_refuses():
            self.assertEqual(self.refund().status_code, 400)
        self.assertEqual((self.read()['status'], self.alerts()), ('PENDING', []))

    def test_a_small_staff_refund_reported_last_does_not_end_an_order_paid_twice(self):
        self.razorpay.loses_answers = True
        self.refund(amount='100.00', reason='Broken pack')
        self.razorpay.loses_answers = False
        self.pay_twice()
        self.razorpay.refunds['by-hand'] = {
            'id': 'rfnd_9', 'payment_id': 'pay_1', 'amount': 32700, 'status': 'pending',
        }
        self.deliver('refund.processed', self.razorpay.finish_refund('by-hand'), 'evt_2')
        self.reconcile()
        self.sign_in(self.staff_token)
        self.assertEqual((self.read()['status'], self.packs()), ('PENDING', 8))
        self.assertEqual((self.sent_back(), self.alerts()), ([10000, 32700], []))

    def test_staff_who_refund_the_order_end_it_even_if_a_second_payment_arrived(self):
        self.razorpay.loses_answers = True
        self.assertEqual(self.refund().status_code, 503)
        self.razorpay.loses_answers = False
        self.pay_twice()
        self.let_a_minute_pass()
        self.assertEqual(self.refund().status_code, 200)
        self.assertEqual(self.read()['status'], 'CANCELLED')
        self.reconcile()
        self.assertEqual(self.sent_back(), [42700, 42700])

    def test_a_part_refund_keeps_the_order_until_the_rest_went_back_too(self):
        self.refund('refund-key-1', amount='426.99')
        self.assertEqual((self.read()['status'], self.packs()), ('PENDING', 8))
        self.refund('refund-key-2', amount='0.01')
        self.assertEqual((self.read()['status'], self.packs()), ('CANCELLED', 10))

    def test_a_refund_that_failed_does_not_count_as_money_sent_back(self):
        self.refund('refund-key-1', amount='300.00')
        self.deliver('refund.failed', self.razorpay.finish_refund('refund-key-1', 'failed'))
        self.sign_in(self.staff_token)
        self.refund('refund-key-2', amount='127.00')
        self.assertEqual((self.read()['status'], self.packs()), ('PENDING', 8))

    def test_a_refund_without_an_answer_does_not_cancel_yet(self):
        self.razorpay.error = ServerError('timeout')
        self.refund()
        self.assertEqual((self.read()['status'], self.packs()), ('PENDING', 8))

    def test_a_full_refund_made_at_razorpay_cancels_a_packed_order(self):
        Order.objects.update(status='PACKED')
        self.razorpay.refunds['by-hand'] = {
            'id': 'rfnd_9', 'payment_id': 'pay_1', 'amount': 42700, 'status': 'pending',
        }
        self.deliver('refund.processed', self.razorpay.finish_refund('by-hand'))
        self.sign_in(self.staff_token)
        seen = self.read()
        self.assertEqual((seen['status'], seen['refund_state']), ('CANCELLED', 'SENT_BACK'))
        self.assertEqual(
            (seen['cancellation']['cancelled_by'], seen['cancellation']['reason']), ('SHOP', 'REFUNDED'),
        )
        self.assertEqual(self.packs(), 10)

    def test_a_shipped_order_stays_shipped_when_it_is_refunded(self):
        Order.objects.update(status='SHIPPED')
        self.refund()
        self.assertEqual((self.read()['status'], self.packs()), ('SHIPPED', 8))
