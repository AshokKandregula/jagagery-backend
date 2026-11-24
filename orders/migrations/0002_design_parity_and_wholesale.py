import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('catalog', '0005_design_parity_fields'),
        ('orders', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='orderitem', name='batch',
            field=models.ForeignKey(
                blank=True, help_text='Lot reserved for this line at checkout.', null=True,
                on_delete=django.db.models.deletion.PROTECT, to='catalog.batch',
            ),
        ),
        migrations.CreateModel(
            name='WholesaleQuote',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('business_name', models.CharField(max_length=160)),
                ('contact_name', models.CharField(max_length=120)),
                ('phone', models.CharField(max_length=20)),
                ('email', models.EmailField(blank=True, max_length=254)),
                ('quantity_kg', models.DecimalField(decimal_places=2, max_digits=9)),
                ('product_form', models.CharField(choices=[('POWDER', 'Powder'), ('CUBES', 'Cubes'), ('BLOCK', 'Block'), ('LIQUID', 'Liquid')], max_length=20)),
                ('status', models.CharField(choices=[('NEW', 'New'), ('QUOTED', 'Quoted'), ('WON', 'Won'), ('CLOSED', 'Closed')], default='NEW', max_length=20)),
                ('quote_value', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                ('expires_on', models.DateField(blank=True, null=True)),
                ('notes', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={'ordering': ['-created_at']},
        ),
    ]
