"""The pure rules behind what a cancelled order says about its money."""

from django.test import SimpleTestCase

from .payment_state import CancelRefundState, cancel_refund_state


class CancelRefundStateTests(SimpleTestCase):
    def test_every_boundary(self):
        for received, on_its_way, sent_back, expected in (
            (0, 0, 0, CancelRefundState.NOTHING_TO_REFUND),
            (100, 0, 0, CancelRefundState.BEING_ARRANGED),
            (100, 99, 0, CancelRefundState.BEING_ARRANGED),
            (100, 100, 0, CancelRefundState.ON_ITS_WAY),
            (100, 1, 99, CancelRefundState.ON_ITS_WAY),
            (100, 0, 99, CancelRefundState.BEING_ARRANGED),
            (100, 0, 100, CancelRefundState.SENT_BACK),
        ):
            with self.subTest(received=received, on_its_way=on_its_way, sent_back=sent_back):
                self.assertEqual(
                    cancel_refund_state(
                        received_paise=received, on_its_way_paise=on_its_way, sent_back_paise=sent_back,
                    ),
                    expected,
                )
