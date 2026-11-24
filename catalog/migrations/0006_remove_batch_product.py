# Generated for the product-neutral lot correction.

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('catalog', '0005_design_parity_fields'),
    ]

    operations = [
        # Remove only the duplicate ownership link. Existing lots, evidence, order
        # snapshots, and trustworthy InventoryItem rows remain untouched.
        migrations.RemoveField(
            model_name='batch',
            name='product',
        ),
    ]
