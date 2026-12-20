from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('vehicles', '0011_vehicle_gross_vehicle_weight_vehicle_is_sleeper')]

    operations = [
        migrations.AddField(
            model_name='drivervehicleassignment',
            name='cancelled_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
