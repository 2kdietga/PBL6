from django.db import migrations, models
from django.utils import timezone


def update_pending_severity(apps, schema_editor):
    Violation = apps.get_model('violations', 'Violation')
    ViolationType = apps.get_model('violations', 'ViolationType')
    alias = schema_editor.connection.alias
    types = ViolationType.objects.using(alias).order_by()
    high = types.filter(code__in=['DROWSINESS', 'HEAD_NOD', 'PHONE_INTERACTION', 'PHONE_NEAR_EAR']).values('pk')
    low = types.filter(code__in=['YAWNING', 'DRINKING_SUSPECTED']).values('pk')
    pending = Violation.objects.using(alias).filter(status='PENDING')
    now = timezone.now()

    pending.filter(violation_type_id__in=high).exclude(severity='HIGH').update(severity='HIGH', updated_at=now)
    pending.filter(violation_type_id__in=low).exclude(severity='LOW').update(severity='LOW', updated_at=now)
    pending.exclude(violation_type_id__in=high).exclude(violation_type_id__in=low).exclude(
        severity='MEDIUM').update(severity='MEDIUM', updated_at=now)


class Migration(migrations.Migration):
    dependencies = [('violations', '0005_evidence_authenticated_videoupload')]

    operations = [
        migrations.AlterField(
            model_name='violation',
            name='severity',
            field=models.CharField(
                choices=[('LOW', 'Thấp'), ('MEDIUM', 'Trung bình'), ('HIGH', 'Nghiêm trọng')],
                max_length=10,
                editable=False,
            ),
        ),
        migrations.RunPython(update_pending_severity, migrations.RunPython.noop),
    ]
