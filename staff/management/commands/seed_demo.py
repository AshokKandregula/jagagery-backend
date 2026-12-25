"""Create deterministic, design-complete demo records without flushing user data."""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import ConsentRecord, Customer
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from compliance.models import LabReport, LotOrigin, ProductionStep
from fulfilment.models import Shipment, TrackingEvent
from orders.models import Address, Coupon, Order, OrderItem, WholesaleQuote
from payments.models import Payment


PRODUCTS = [
    {'name': 'Anakapalli Bellam Block', 'subtitle': 'Fresh-pressed in wooden moulds', 'description': 'Single-origin sugarcane jaggery with a clean caramel finish.', 'sku': 'VAJ-SUG-BLK-500', 'form': 'BLOCK', 'grams': 500, 'price': '180', 'mrp': '210', 'uses': ['chai', 'payasam', 'daily'], 'rating': '4.9', 'reviews': 84, 'lot': 'AJ-114', 'stock': 620},
    {'name': 'Family Bellam Block', 'subtitle': 'The everyday 1 kg block', 'description': 'A larger kitchen block from the same traceable cooperative.', 'sku': 'VAJ-SUG-BLK-1000', 'form': 'BLOCK', 'grams': 1000, 'price': '330', 'mrp': '360', 'uses': ['daily', 'payasam'], 'rating': '4.8', 'reviews': 61, 'lot': 'AJ-114-FAM', 'stock': 96},
    {'name': 'Bellam Cubes', 'subtitle': 'Portioned for chai', 'description': 'Neat, quick-dissolving cubes for chai and coffee.', 'sku': 'VAJ-SUG-CUB-400', 'form': 'CUBES', 'grams': 400, 'price': '220', 'mrp': '250', 'uses': ['chai', 'coffee'], 'rating': '4.8', 'reviews': 47, 'lot': 'AJ-114-CUB', 'stock': 14},
    {'name': 'Bellam Powder', 'subtitle': 'Loose, fine and ready to measure', 'description': 'Fine jaggery for baking, drinks and quick everyday cooking.', 'sku': 'VAJ-SUG-PWD-500', 'form': 'POWDER', 'grams': 500, 'price': '195', 'mrp': '225', 'uses': ['baking', 'chai', 'daily'], 'rating': '4.7', 'reviews': 39, 'lot': 'AJ-114-PWD', 'stock': 9},
    {'name': 'Liquid Bellam', 'subtitle': 'Pourable cane sweetness', 'description': 'Slow-filtered liquid jaggery for breakfast and desserts.', 'sku': 'VAJ-SUG-LQD-350', 'form': 'LIQUID', 'grams': 350, 'price': '240', 'mrp': '275', 'uses': ['baking', 'breakfast'], 'rating': '4.7', 'reviews': 26, 'lot': 'AJ-114-LQD', 'stock': 7},
    {'name': 'Harvest Box', 'subtitle': 'Three forms, one Anakapalli lot', 'description': 'A giftable collection of block, cubes and powder.', 'sku': 'VAJ-SUG-BOX-1400', 'form': 'BLOCK', 'grams': 1400, 'price': '690', 'mrp': '760', 'uses': ['gifting', 'daily'], 'rating': '4.9', 'reviews': 18, 'lot': 'AJ-114-BOX', 'stock': 12},
]


class Command(BaseCommand):
    help = 'Seed deterministic design-demo data. Safe to run repeatedly.'

    @transaction.atomic
    def handle(self, *args, **options):
        variants = []
        batches = []
        for index, spec in enumerate(PRODUCTS):
            product, _ = Product.objects.update_or_create(
                name=spec['name'],
                defaults={
                    'jaggery_type': Product.JaggeryType.SUGARCANE,
                    'subtitle': spec['subtitle'], 'description': spec['description'],
                    'use_cases': spec['uses'],
                    'nutrition': {'iron_mg': '11.4', 'sucrose_g': '72'},
                    'rating': Decimal(spec['rating']),
                    'review_count': spec['reviews'], 'is_published': False,
                },
            )
            variant, _ = ProductVariant.objects.update_or_create(
                sku=spec['sku'],
                defaults={
                    'product': product, 'form': spec['form'], 'pack_size_grams': spec['grams'],
                    'price': Decimal(spec['price']), 'mrp': Decimal(spec['mrp']), 'is_active': True,
                },
            )
            batch, _ = Batch.objects.update_or_create(
                batch_code=spec['lot'],
                defaults={
                    'manufactured_on': date(2026, 1, 12),
                    'expires_on': date(2026, 10, 12),
                    'purity_note': 'Single origin',
                    'pressed_kg': Decimal('1240') if index == 0 else Decimal('180'),
                    'remaining_kg': Decimal('310') if index == 0 else Decimal(str(spec['stock'] * spec['grams'] / 1000)),
                    'status': Batch.Status.OPEN,
                },
            )
            InventoryItem.objects.update_or_create(variant=variant, batch=batch, defaults={'quantity': spec['stock']})
            LabReport.objects.update_or_create(
                batch=batch,
                defaults={
                    'lab_name': 'Envirocare Labs', 'report_date': date(2026, 1, 13),
                    'sulphur_detected': False, 'moisture_pct': Decimal('4.1'),
                    'best_before': date(2026, 10, 12), 'is_cleared': True,
                    # Explicit blank: a rerun keeps the stored value of any field left out here.
                    'fssai_licence': '',
                },
            )
            LotOrigin.objects.update_or_create(
                batch=batch,
                defaults={'mill': 'Anakapalli, Andhra Pradesh', 'farms': 'Sattiraju Cooperative · Bommu Farm · Devi Plot · Rao Fields'},
            )
            for label, detail, happened_on in [
                ('Cane cut', 'Cut at first light on cooperative farms', date(2026, 1, 11)),
                ('Cane crushed', 'Crushed within four hours of cutting', date(2026, 1, 11)),
                ('Open-pan boil', 'Nine hours in an iron kadhai', date(2026, 1, 12)),
                ('Set and sealed', 'Pressed in wooden moulds', date(2026, 1, 12)),
                ('Lab cleared', 'Results are in the report', date(2026, 1, 13)),
            ]:
                ProductionStep.objects.update_or_create(batch=batch, label=label, defaults={'detail': detail, 'happened_on': happened_on})
            product.is_published = True
            product.full_clean()
            product.save(update_fields=['is_published'])
            variants.append(variant)
            batches.append(batch)

        Coupon.objects.update_or_create(code='HARVEST10', defaults={'percent_off': 10, 'amount_off': None, 'min_subtotal': 500, 'is_active': True, 'is_public': True})
        customer, _ = Customer.objects.update_or_create(phone='+919845022319', defaults={'name': 'Ananya Rao'})
        Address.objects.update_or_create(customer=customer, line='12 Mill Road', pincode='531001', defaults={'name': 'Ananya Rao', 'phone': customer.phone, 'city': 'Anakapalli', 'state': 'Andhra Pradesh'})
        for purpose, granted in [(ConsentRecord.Purpose.FULFILMENT, True), (ConsentRecord.Purpose.MARKETING, False)]:
            if not ConsentRecord.objects.filter(customer=customer, purpose=purpose).exists():
                ConsentRecord.objects.create(customer=customer, purpose=purpose, granted=granted)

        order_specs = [
            ('VAJ-24119', Order.Status.SHIPPED, Order.PaymentMethod.UPI, 0),
            ('VAJ-24120', Order.Status.PENDING, Order.PaymentMethod.COD, 1),
            ('VAJ-24121', Order.Status.PACKED, Order.PaymentMethod.CARD, 2),
            ('VAJ-24122', Order.Status.DELIVERED, Order.PaymentMethod.NETBANKING, 3),
        ]
        now = timezone.now()
        for code, order_status, method, index in order_specs:
            variant = variants[index]
            batch = batches[index]
            subtotal = variant.price * 2
            discount = (subtotal * Decimal('0.10')).quantize(Decimal('0.01'))
            shipping = Decimal('0') if subtotal >= Decimal('799') else Decimal('49')
            total = subtotal - discount + shipping
            order, _ = Order.objects.update_or_create(
                code=code,
                defaults={'customer': customer, 'status': order_status, 'payment_method': method, 'ship_name': 'Ananya Rao', 'ship_phone': customer.phone, 'ship_line': '12 Mill Road', 'ship_city': 'Anakapalli', 'ship_pincode': '531001', 'ship_state': 'Andhra Pradesh', 'subtotal': subtotal, 'discount': discount, 'shipping': shipping, 'total': total, 'coupon_code': 'HARVEST10'},
            )
            OrderItem.objects.update_or_create(order=order, variant=variant, batch=batch, defaults={'quantity': 2, 'unit_price': variant.price, 'line_total': subtotal})
            provider = Payment.Provider.COD if method == Order.PaymentMethod.COD else Payment.Provider.RAZORPAY
            payment_status = Payment.Status.PENDING if provider == Payment.Provider.COD else Payment.Status.PAID
            fee = Decimal('25') if provider == Payment.Provider.COD else Decimal('0')
            Payment.objects.update_or_create(order=order, defaults={'provider': provider, 'status': payment_status, 'handling_fee': fee, 'amount': total + fee, 'provider_ref': f'demo_{code.lower()}', 'paid_at': now if payment_status == Payment.Status.PAID else None})

        tracked_order = Order.objects.get(code='VAJ-24119')
        shipment, _ = Shipment.objects.update_or_create(order=tracked_order, defaults={'courier': 'Delhivery', 'awb': '8829110234', 'status': Shipment.Status.IN_TRANSIT, 'expected_delivery': timezone.localdate() + timedelta(days=1), 'delivery_partner_name': 'Ramesh K.', 'delivery_partner_phone': '+919900000100', 'map_latitude': Decimal('17.686815'), 'map_longitude': Decimal('83.218483')})
        for hours, label, detail in [
            (30, 'Order placed', 'Lot AJ-114 reserved'),
            (26, 'Packed at the mill', 'Packed from lot AJ-114'),
            (14, 'Left Anakapalli hub', 'Delhivery line haul'),
            (2, 'Out for delivery', 'Your local delivery partner has the parcel'),
        ]:
            TrackingEvent.objects.update_or_create(shipment=shipment, label=label, defaults={'detail': detail, 'happened_at': now - timedelta(hours=hours)})

        quote_rows = [
            ('Vizag Organics', {'contact_name': 'Maya', 'phone': '+919900001122', 'email': 'maya@example.com', 'quantity_kg': Decimal('50'), 'product_form': ProductVariant.Form.BLOCK, 'status': WholesaleQuote.Status.NEW, 'notes': 'Monthly supply'}),
            ('Coastal Kitchens', {'contact_name': 'Ravi', 'phone': '+919900003344', 'email': 'ravi@example.com', 'quantity_kg': Decimal('120'), 'product_form': ProductVariant.Form.POWDER, 'status': WholesaleQuote.Status.QUOTED, 'quote_value': Decimal('31800'), 'expires_on': timezone.localdate() + timedelta(days=14), 'notes': 'Food-service packs'}),
        ]
        for business, defaults in quote_rows:
            WholesaleQuote.objects.update_or_create(business_name=business, defaults=defaults)

        user, _ = User.objects.get_or_create(username='mill-lead')
        user.first_name = 'Amrutha'
        user.email = 'mill@example.com'
        user.is_staff = True
        user.set_password('demo-pass')
        user.save()
        self.stdout.write(self.style.SUCCESS('Demo data ready: 6 products, AJ-114, 4 orders, 2 wholesale quotes, mill-lead.'))
