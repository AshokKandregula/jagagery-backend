"""Migration coverage for removing legacy Batch.product without inventing stock."""

from datetime import date, timedelta

from django.db import connection
from django.utils import timezone
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class ProductNeutralBatchMigrationTests(TransactionTestCase):
    migrate_from = [
        ('catalog', '0005_design_parity_fields'),
        ('compliance', '0001_initial'),
        ('orders', '0002_design_parity_and_wholesale'),
    ]
    migrate_to = [
        ('catalog', '0006_remove_batch_product'),
        ('compliance', '0001_initial'),
        ('orders', '0002_design_parity_and_wholesale'),
    ]

    def setUp(self):
        super().setUp()
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        old_apps = executor.loader.project_state(self.migrate_from).apps

        Product = old_apps.get_model('catalog', 'Product')
        ProductVariant = old_apps.get_model('catalog', 'ProductVariant')
        Batch = old_apps.get_model('catalog', 'Batch')
        InventoryItem = old_apps.get_model('catalog', 'InventoryItem')
        LabReport = old_apps.get_model('compliance', 'LabReport')
        LotOrigin = old_apps.get_model('compliance', 'LotOrigin')
        ProductionStep = old_apps.get_model('compliance', 'ProductionStep')

        product = Product.objects.create(name='Legacy Bellam')
        variant = ProductVariant.objects.create(
            product=product, pack_size_grams=500, price='100', mrp='110',
        )
        allocated = Batch.objects.create(
            product=product,
            batch_code='LEGACY-ALLOCATED',
            manufactured_on=date(2026, 1, 1),
            expires_on=timezone.localdate() + timedelta(days=365),
        )
        unallocated = Batch.objects.create(
            product=product,
            batch_code='LEGACY-UNALLOCATED',
            manufactured_on=date(2026, 1, 2),
            expires_on=timezone.localdate() + timedelta(days=366),
        )
        InventoryItem.objects.create(variant=variant, batch=allocated, quantity=5)
        LabReport.objects.create(
            batch=unallocated,
            lab_name='Legacy Lab',
            report_date=date(2026, 1, 3),
            is_cleared=True,
        )
        LotOrigin.objects.create(batch=unallocated, mill='Legacy Mill')
        ProductionStep.objects.create(
            batch=unallocated,
            label='Pressed',
            happened_on=date(2026, 1, 2),
        )

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        self.apps = executor.loader.project_state(self.migrate_to).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_lots_evidence_and_existing_allocations_survive_without_synthesis(self):
        Batch = self.apps.get_model('catalog', 'Batch')
        InventoryItem = self.apps.get_model('catalog', 'InventoryItem')
        LabReport = self.apps.get_model('compliance', 'LabReport')
        LotOrigin = self.apps.get_model('compliance', 'LotOrigin')
        ProductionStep = self.apps.get_model('compliance', 'ProductionStep')

        self.assertEqual(Batch.objects.count(), 2)
        self.assertFalse(any(field.name == 'product' for field in Batch._meta.fields))
        self.assertEqual(InventoryItem.objects.count(), 1)
        self.assertEqual(LabReport.objects.count(), 1)
        self.assertEqual(LotOrigin.objects.count(), 1)
        self.assertEqual(ProductionStep.objects.count(), 1)
        self.assertFalse(
            InventoryItem.objects.filter(batch__batch_code='LEGACY-UNALLOCATED').exists()
        )
