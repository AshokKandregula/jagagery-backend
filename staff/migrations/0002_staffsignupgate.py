from django.conf import settings
from django.db import migrations, models
from django.utils import timezone


def initialize_staff_signup_gate(apps, schema_editor):
    StaffSignupGate = apps.get_model('staff', 'StaffSignupGate')
    app_label, model_name = settings.AUTH_USER_MODEL.split('.')
    User = apps.get_model(app_label, model_name)
    claimed_at = timezone.now() if User.objects.filter(is_staff=True).exists() else None
    StaffSignupGate.objects.update_or_create(pk=1, defaults={'claimed_at': claimed_at})


class Migration(migrations.Migration):

    dependencies = [
        ('staff', '0001_initial'),
    ]

    operations = [
        migrations.CreateModel(
            name='StaffSignupGate',
            fields=[
                ('id', models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
                ('claimed_at', models.DateTimeField(blank=True, editable=False, null=True)),
            ],
        ),
        migrations.RunPython(initialize_staff_signup_gate, migrations.RunPython.noop),
    ]
