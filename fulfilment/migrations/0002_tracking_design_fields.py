from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('fulfilment', '0001_initial')]

    operations = [
        migrations.AddField(model_name='shipment', name='delivery_partner_name', field=models.CharField(blank=True, max_length=80)),
        migrations.AddField(model_name='shipment', name='delivery_partner_phone', field=models.CharField(blank=True, max_length=20)),
        migrations.AddField(model_name='shipment', name='map_latitude', field=models.DecimalField(blank=True, decimal_places=6, max_digits=9, null=True)),
        migrations.AddField(model_name='shipment', name='map_longitude', field=models.DecimalField(blank=True, decimal_places=6, max_digits=9, null=True)),
    ]
