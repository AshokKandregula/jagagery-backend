"""Tests for GST on orders (PRD FR-31…FR-34): the calculation and the order API."""

from datetime import timedelta
from decimal import Decimal

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status

from catalog.models import Batch, InventoryItem, Product, ProductVariant
from payments.testing import use_fake_razorpay

from .models import Coupon, Order
from .tax import allocate_discount, line_tax
from .tests import CheckoutTestBase


# =============================================================================
# 1) The pure calculation — no database.
# =============================================================================

class LineTaxTests(SimpleTestCase):
    def test_five_percent_of_360(self):
        self.assertEqual(line_tax(Decimal('360.00'), Decimal('5.00')), Decimal('18.00'))

    def test_zero_rate_is_zero_tax(self):
        self.assertEqual(line_tax(Decimal('360.00'), Decimal('0')), Decimal('0.00'))

    def test_rounds_half_up_to_the_paisa(self):
        # 0.50 × 5% = 0.025 → 0.03 (half-up), not 0.02 (banker's rounding).
        self.assertEqual(line_tax(Decimal('0.50'), Decimal('5')), Decimal('0.03'))
        # 33.33 × 12% = 3.9996 → 4.00
        self.assertEqual(line_tax(Decimal('33.33'), Decimal('12')), Decimal('4.00'))

    def test_fractional_rate(self):
        self.assertEqual(line_tax(Decimal('200.00'), Decimal('2.5')), Decimal('5.00'))


class AllocateDiscountTests(SimpleTestCase):
    def test_no_discount_gives_zero_shares(self):
        shares = allocate_discount([Decimal('100.00'), Decimal('50.00')], Decimal('0'))
        self.assertEqual(shares, [Decimal('0.00'), Decimal('0.00')])

    def test_single_line_takes_the_whole_discount(self):
        self.assertEqual(
            allocate_discount([Decimal('900.00')], Decimal('90.00')), [Decimal('90.00')],
        )

    def test_shares_are_proportional(self):
        shares = allocate_discount([Decimal('600.00'), Decimal('300.00')], Decimal('90.00'))
        self.assertEqual(shares, [Decimal('60.00'), Decimal('30.00')])

    def test_shares_always_sum_to_the_discount(self):
        # 10.00 over three equal lines is 3.333… each: one paisa is left over.
        lines = [Decimal('100.00')] * 3
        shares = allocate_discount(lines, Decimal('10.00'))
        self.assertEqual(sum(shares), Decimal('10.00'))
        self.assertEqual(sorted(shares), [Decimal('3.33'), Decimal('3.33'), Decimal('3.34')])

    def test_leftover_paise_go_to_the_largest_remainders(self):
        # Shares before rounding: 0.3333…, 0.6666… → floors 0.33, 0.66; the spare
        # paisa goes to the second line (remainder .67 beats .33).
        shares = allocate_discount([Decimal('100.00'), Decimal('200.00')], Decimal('1.00'))
        self.assertEqual(shares, [Decimal('0.33'), Decimal('0.67')])

    def test_zero_subtotal_gives_zero_shares(self):
        shares = allocate_discount([Decimal('0.00'), Decimal('0.00')], Decimal('5.00'))
        self.assertEqual(shares, [Decimal('0.00'), Decimal('0.00')])

    def test_no_lines(self):
        self.assertEqual(allocate_discount([], Decimal('5.00')), [])

    def test_a_discount_larger_than_the_subtotal_is_capped_at_the_subtotal(self):
        # Review finding B6: a share must never exceed its line, or the taxable
        # value (and the tax) would go negative.
        shares = allocate_discount([Decimal('10.00'), Decimal('5.00')], Decimal('20.00'))
        self.assertEqual(shares, [Decimal('10.00'), Decimal('5.00')])

    def test_a_negative_discount_gives_zero_shares(self):
        shares = allocate_discount([Decimal('10.00')], Decimal('-1.00'))
        self.assertEqual(shares, [Decimal('0.00')])


# =============================================================================
# 2) The order API — GST calculated by the server and frozen on the order.
# =============================================================================

class OrderTaxTests(CheckoutTestBase):
    url = '/api/orders/'

    def _second_product(self, rate, price='100.00'):
        """Another sellable product with its own GST rate."""
        product = Product.objects.create(
            name=f'Jaggery {rate}', is_published=True, gst_rate=Decimal(rate),
        )
        variant = ProductVariant.objects.create(
            product=product, form=ProductVariant.Form.POWDER, pack_size_grams=250,
            price=Decimal(price), mrp=Decimal('150.00'),
        )
        today = timezone.localdate()
        batch = Batch.objects.create(
            batch_code=f'AJ-TAX-{product.pk}', manufactured_on=today,
            expires_on=today + timedelta(days=90),
            pressed_kg=Decimal('50.00'), remaining_kg=Decimal('50.00'),
        )
        InventoryItem.objects.create(variant=variant, batch=batch, quantity=50)
        return variant

    def test_new_products_default_to_five_percent(self):
        self.assertEqual(self.product.gst_rate, Decimal('5.00'))

    def test_gst_is_added_on_top_of_the_goods_value(self):
        # AC-32.1: 2 × ₹180 = ₹360 at 5% → GST ₹18.00; ₹49 shipping is not taxed.
        response = self.client.post(self.url, self._order_payload(quantity=2), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data['tax']), Decimal('18.00'))
        self.assertEqual(Decimal(response.data['shipping']), Decimal('49.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('427.00'))

    def test_each_line_records_rate_taxable_value_and_tax(self):
        response = self.client.post(self.url, self._order_payload(quantity=2), format='json')

        line = response.data['items'][0]
        self.assertEqual(Decimal(line['tax_rate']), Decimal('5.00'))
        self.assertEqual(Decimal(line['taxable_value']), Decimal('360.00'))
        self.assertEqual(Decimal(line['tax_amount']), Decimal('18.00'))

    def test_only_taxable_lines_carry_gst(self):
        # AC-32.2: a 5% line and a 0% line in one order.
        exempt = self._second_product('0')
        payload = self._order_payload(quantity=2)
        payload['items'].append({'variant': exempt.id, 'quantity': 1})

        response = self.client.post(self.url, payload, format='json')

        by_rate = {Decimal(i['tax_rate']): Decimal(i['tax_amount']) for i in response.data['items']}
        self.assertEqual(by_rate, {Decimal('5.00'): Decimal('18.00'), Decimal('0.00'): Decimal('0.00')})
        self.assertEqual(Decimal(response.data['tax']), Decimal('18.00'))

    def test_order_tax_is_the_sum_of_line_tax(self):
        other = self._second_product('12', price='100.00')
        payload = self._order_payload(quantity=2)                 # 360 @ 5%  → 18.00
        payload['items'].append({'variant': other.id, 'quantity': 1})   # 100 @ 12% → 12.00

        response = self.client.post(self.url, payload, format='json')

        line_sum = sum(Decimal(i['tax_amount']) for i in response.data['items'])
        self.assertEqual(Decimal(response.data['tax']), Decimal('30.00'))
        self.assertEqual(line_sum, Decimal('30.00'))

    def test_gst_is_charged_on_the_discounted_value(self):
        # AC-32.3: 5 × ₹180 = ₹900; 10% coupon = ₹90 off → taxable ₹810 → GST ₹40.50.
        Coupon.objects.create(code='HARVEST10', percent_off=10)
        response = self.client.post(
            self.url, self._order_payload(quantity=5, coupon='HARVEST10'), format='json',
        )

        self.assertEqual(Decimal(response.data['discount']), Decimal('90.00'))
        self.assertEqual(Decimal(response.data['tax']), Decimal('40.50'))
        self.assertEqual(Decimal(response.data['total']), Decimal('850.50'))   # 900 − 90 + 0 + 40.50

    def test_line_taxable_values_sum_to_subtotal_minus_discount(self):
        # AC-32.3 with mixed rates: the discount is shared across lines pro rata.
        Coupon.objects.create(code='FLAT50', amount_off=Decimal('50'))
        other = self._second_product('12', price='100.00')
        payload = self._order_payload(quantity=2, coupon='FLAT50')      # 360
        payload['items'].append({'variant': other.id, 'quantity': 3})   # 300

        response = self.client.post(self.url, payload, format='json')

        taxable = sum(Decimal(i['taxable_value']) for i in response.data['items'])
        self.assertEqual(taxable, Decimal('610.00'))    # 660 − 50
        # 360 − 27.27 = 332.73 @ 5% = 16.64 ; 300 − 22.73 = 277.27 @ 12% = 33.27
        self.assertEqual(Decimal(response.data['tax']), Decimal('49.91'))

    def test_client_supplied_tax_and_total_are_ignored(self):
        # AC-32.4
        payload = self._order_payload(quantity=2)
        payload['tax'] = '0.00'
        payload['total'] = '1.00'
        payload['items'][0]['tax_amount'] = '0.00'

        response = self.client.post(self.url, payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data['tax']), Decimal('18.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('427.00'))

    def test_changing_the_product_rate_does_not_alter_an_existing_order(self):
        # AC-33.1
        order_id = self.client.post(
            self.url, self._order_payload(quantity=2), format='json',
        ).data['id']

        self.product.gst_rate = Decimal('12.00')
        self.product.save(update_fields=['gst_rate'])

        response = self.client.get(f'{self.url}{order_id}/')
        self.assertEqual(Decimal(response.data['tax']), Decimal('18.00'))
        self.assertEqual(Decimal(response.data['items'][0]['tax_rate']), Decimal('5.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('427.00'))

    def test_an_order_from_before_gst_reports_zero_tax_and_its_original_total(self):
        # AC-33.2: rows created without tax fields (as old rows are after migrating).
        order = Order.objects.create(
            customer=self.customer, ship_name='A', ship_phone='1', ship_line='x',
            ship_city='y', ship_pincode='1', ship_state='z',
            subtotal=Decimal('360.00'), shipping=Decimal('49.00'), total=Decimal('409.00'),
        )

        response = self.client.get(f'{self.url}{order.id}/')

        self.assertEqual(Decimal(response.data['tax']), Decimal('0.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('409.00'))

    def test_a_zero_rated_product_adds_no_gst(self):
        self.product.gst_rate = Decimal('0')
        self.product.save(update_fields=['gst_rate'])

        response = self.client.post(self.url, self._order_payload(quantity=2), format='json')

        self.assertEqual(Decimal(response.data['tax']), Decimal('0.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('409.00'))

    def test_a_bag_line_split_across_two_lots_is_taxed_on_each_part(self):
        # Stock is reserved per lot, so one bag line can become two order lines.
        today = timezone.localdate()
        InventoryItem.objects.filter(variant=self.variant).update(quantity=1)
        newer = Batch.objects.create(
            batch_code='AJ-NEWER', manufactured_on=today + timedelta(days=0),
            expires_on=today + timedelta(days=120),
            pressed_kg=Decimal('10.00'), remaining_kg=Decimal('10.00'),
        )
        InventoryItem.objects.create(variant=self.variant, batch=newer, quantity=1)

        response = self.client.post(self.url, self._order_payload(quantity=2), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(response.data['items']), 2)
        for line in response.data['items']:
            self.assertEqual(Decimal(line['tax_amount']), Decimal('9.00'))
        self.assertEqual(Decimal(response.data['tax']), Decimal('18.00'))


class CatalogGstRateTests(CheckoutTestBase):
    def test_public_catalog_returns_each_products_gst_rate(self):
        # AC-31.1
        listing = self.client.get('/api/products/')
        detail = self.client.get(f'/api/products/{self.product.id}/')

        self.assertEqual(listing.data[0]['gst_rate'], '5.00')
        self.assertEqual(detail.data['gst_rate'], '5.00')

    def test_public_catalog_cannot_change_the_rate(self):
        response = self.client.patch(
            f'/api/products/{self.product.id}/', {'gst_rate': '0'}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


# =============================================================================
# 3) Added by QA (Murat) — consequences and edges the story's ACs do not name.
# =============================================================================

class OrderTaxConsequenceTests(CheckoutTestBase):
    url = '/api/orders/'

    def test_the_amount_collected_includes_gst(self):
        # FR-32: what the customer pays by UPI is the order total including GST.
        use_fake_razorpay(self)
        order = self.client.post(self.url, self._order_payload(quantity=2), format='json').data

        payment = self.client.post('/api/payments/', {'order': order['id']}, format='json')

        self.assertEqual(payment.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(payment.data['amount']), Decimal('427.00'))

    def test_cod_collects_gst_plus_the_untaxed_handling_fee(self):
        order = self.client.post(
            self.url, self._order_payload(quantity=2, method='COD'), format='json',
        ).data

        payment = self.client.post('/api/payments/', {'order': order['id']}, format='json')

        # The handling fee is added by payments on top of the order total; it carries
        # no GST and is not part of order.tax.
        self.assertEqual(Decimal(order['tax']), Decimal('18.00'))
        self.assertGreater(Decimal(payment.data['amount']), Decimal(order['total']))
        self.assertEqual(
            Decimal(payment.data['amount']) - Decimal(order['total']),
            Decimal(payment.data['handling_fee']),
        )

    def test_a_coupon_that_covers_the_whole_subtotal_leaves_nothing_to_tax(self):
        Coupon.objects.create(code='FREEBIE', percent_off=100)

        response = self.client.post(
            self.url, self._order_payload(quantity=2, coupon='FREEBIE'), format='json',
        )

        self.assertEqual(Decimal(response.data['tax']), Decimal('0.00'))
        self.assertEqual(Decimal(response.data['items'][0]['taxable_value']), Decimal('0.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('49.00'))   # shipping only

    def test_free_shipping_is_decided_before_gst(self):
        # ₹780 of goods + ₹39 GST = ₹819, but the threshold looks at goods only.
        self.variant.price = Decimal('195.00')
        self.variant.save(update_fields=['price'])

        response = self.client.post(self.url, self._order_payload(quantity=4), format='json')

        self.assertEqual(Decimal(response.data['subtotal']), Decimal('780.00'))
        self.assertEqual(Decimal(response.data['shipping']), Decimal('49.00'))
        self.assertEqual(Decimal(response.data['tax']), Decimal('39.00'))
        self.assertEqual(Decimal(response.data['total']), Decimal('868.00'))


# =============================================================================
# 4) Added after code review.
# =============================================================================

class LotSplitRoundingTests(CheckoutTestBase):
    """Review finding B1 — accepted and pinned here so it cannot change unnoticed.

    Order lines are per LOT (stock is reserved lot by lot) and GST is rounded per
    order line. So when one bag line is served from two lots and the half-paisa
    rounds up on each part, the customer pays one paisa more than if the same
    quantity had come from a single lot.
    """

    url = '/api/orders/'

    def setUp(self):
        super().setUp()
        self.variant.price = Decimal('10.10')
        self.variant.save(update_fields=['price'])

    def test_one_lot_two_units(self):
        response = self.client.post(self.url, self._order_payload(quantity=2), format='json')

        self.assertEqual(len(response.data['items']), 1)
        self.assertEqual(Decimal(response.data['tax']), Decimal('1.01'))   # 20.20 × 5%

    def test_two_lots_one_unit_each_costs_one_paisa_more(self):
        today = timezone.localdate()
        InventoryItem.objects.filter(variant=self.variant).update(quantity=1)
        second = Batch.objects.create(
            batch_code='AJ-SPLIT', manufactured_on=today,
            expires_on=today + timedelta(days=120),
            pressed_kg=Decimal('10.00'), remaining_kg=Decimal('10.00'),
        )
        InventoryItem.objects.create(variant=self.variant, batch=second, quantity=1)

        response = self.client.post(self.url, self._order_payload(quantity=2), format='json')

        self.assertEqual(len(response.data['items']), 2)
        # 10.10 × 5% = 0.505 → 0.51 on each part.
        self.assertEqual(Decimal(response.data['tax']), Decimal('1.02'))


class CheckoutVariantLoadingTests(SimpleTestCase):
    """Review finding B7: checkout reads each product's GST rate, so the order
    input must load the product in the same query as its variant, not in a second
    query per item. (Variants are still fetched one by one, and the order
    *response* still looks products up per line; both behaved that way before
    GST and are not changed here.)"""

    def test_order_items_load_the_product_with_the_variant(self):
        from .serializers import OrderItemInputSerializer

        queryset = OrderItemInputSerializer().fields['variant'].queryset

        self.assertIn('product', queryset.query.select_related or {})
