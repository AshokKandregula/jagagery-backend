from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('catalog', '0004_productvariant_sku')]

    operations = [
        migrations.AddField(model_name='product', name='subtitle', field=models.CharField(blank=True, max_length=180)),
        migrations.AddField(model_name='product', name='use_cases', field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name='product', name='nutrition', field=models.JSONField(blank=True, default=dict)),
        migrations.AddField(model_name='product', name='rating', field=models.DecimalField(decimal_places=1, default=Decimal('0.0'), max_digits=2)),
        migrations.AddField(model_name='product', name='review_count', field=models.PositiveIntegerField(default=0)),
        migrations.AddField(model_name='batch', name='pressed_kg', field=models.DecimalField(decimal_places=2, default=Decimal('0'), max_digits=9)),
        migrations.AddField(model_name='batch', name='remaining_kg', field=models.DecimalField(decimal_places=2, default=Decimal('0'), max_digits=9)),
        migrations.AddField(model_name='batch', name='status', field=models.CharField(choices=[('OPEN', 'Open'), ('CLOSED', 'Closed')], default='OPEN', max_length=10)),
    ]
