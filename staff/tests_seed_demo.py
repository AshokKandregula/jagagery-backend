"""seed_demo makes no lab or licence claim that a cleared lab report does not back."""

import json
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import AuthToken
from catalog.models import Batch, Product
from compliance.models import LabReport, ProductionStep
from fulfilment.models import TrackingEvent
from orders.models import Order

CLAIM = r'(?i)sul(ph|f)ur|bleach|chemical|moisture|\blab(?!el)|certif|fssai|licen[cs]e|\d{14}'


def seed():
    call_command('seed_demo', stdout=StringIO())


def without_empty_fields(value):
    """What a customer can read: the name of an empty field ("lab": "") is not a claim."""
    if isinstance(value, dict):
        return {
            key: without_empty_fields(item)
            for key, item in value.items() if item not in (None, '')
        }
    if isinstance(value, list):
        return [without_empty_fields(item) for item in value]
    return value


class SeedDemoClaimsTests(APITestCase):
    def test_lots_without_a_report_make_no_lab_or_licence_claim(self):
        seed()

        self.assert_no_claim_without_a_report()

    def test_certificates_take_lab_facts_from_the_report_only(self):
        seed()

        self.assert_certificates_state_only_the_report()

    def test_rerun_removes_the_claims_an_earlier_seed_wrote(self):
        seed()
        Product.objects.update(
            description='Cubes without sulphur or bleach.',
            nutrition={'sulphur': 'None', 'moisture_pct': '4.1'},
        )
        Batch.objects.update(purity_note='Sulphur not detected')
        LabReport.objects.update(fssai_licence='10021003000456')
        ProductionStep.objects.update(detail='Sulphur not detected · moisture 4.1%')
        TrackingEvent.objects.update(detail='Certificate and lab report enclosed')

        seed()

        self.assert_certificates_state_only_the_report()
        self.assert_no_claim_without_a_report()

    def assert_certificates_state_only_the_report(self):
        self.assertEqual(Batch.objects.count(), 6)
        for batch in Batch.objects.all():
            with self.subTest(lot=batch.batch_code):
                certificate = self.client.get(
                    f'/api/batches/{batch.batch_code}/certificate/',
                ).json()

                self.assertEqual(certificate['sulphur'], 'Not detected')
                self.assertEqual(Decimal(str(certificate['moisture_pct'])), Decimal('4.1'))
                self.assertEqual(certificate['lab'], 'Envirocare Labs')
                self.assertEqual(certificate['fssai_licence'], '')
                steps = certificate['production_log']
                self.assertEqual(len(steps), 5)
                self.assertNotRegex(str(steps), '(?i)sulphur|moisture')
                details = [step['detail'] for step in steps]
                for text in [certificate['mill'], certificate['farms'], *details]:
                    self.assertNotRegex(text, CLAIM)

    def assert_no_claim_without_a_report(self):
        LabReport.objects.all().delete()
        # An expired lot is not published, and the demo lots have fixed dates.
        Batch.objects.update(expires_on=timezone.localdate() + timedelta(days=30))
        order = Order.objects.get(code='VAJ-24119')
        token = AuthToken.objects.create(key='f' * 40, customer=order.customer)
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')

        products = self.client.get('/api/products/').json()
        tracking = self.client.get(f'/api/orders/{order.pk}/tracking/').json()

        self.assertEqual(len([p for p in products if p['current_lot']]), 6)
        self.assertEqual(len(tracking['shipment']['events']), 4)
        for page in [*products, tracking]:
            with self.subTest(page=page.get('name', 'tracking')):
                self.assertNotRegex(
                    json.dumps(without_empty_fields(page), ensure_ascii=False), CLAIM,
                )
