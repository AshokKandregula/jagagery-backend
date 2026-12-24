"""Customers who ordered before checkout kept a name get the name on their first order."""

from django.db import migrations
from django.db.models import OuterRef, Subquery


def name_customers(apps, schema_editor):
    named_orders = apps.get_model('orders', 'Order').objects.exclude(ship_name='')
    first = named_orders.filter(customer=OuterRef('pk')).order_by('created_at', 'pk')
    unnamed = apps.get_model('accounts', 'Customer').objects.filter(
        name='', pk__in=named_orders.values('customer'),
    )
    unnamed.update(name=Subquery(first.values('ship_name')[:1]))


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
        ('orders', '0006_order_delivered_at'),
    ]

    operations = [
        # Undoing it leaves the names: nothing tells a filled name from one that was there.
        migrations.RunPython(name_customers, migrations.RunPython.noop),
    ]
