from django.db import migrations


def link_open_sessions(apps, schema_editor):
    Session = apps.get_model('driving', 'DrivingSession')
    Trip = apps.get_model('driving', 'DrivingTrip')
    database = schema_editor.connection.alias
    # Only explicit shift/device relationships are used. Never invent historical completion.
    for session in Session.objects.using(database).filter(status='STARTED', shift_id__isnull=False, source_device_id__isnull=False).iterator():
        members = Session.objects.using(database).filter(shift_id=session.shift_id,
            vehicle_id=session.vehicle_id, source_device_id=session.source_device_id)
        first = members.order_by('started_at', 'pk').first()
        trip = Trip.objects.using(database).create(shift_id=session.shift_id,
            vehicle_id=session.vehicle_id, source_device_id=session.source_device_id, started_at=first.started_at)
        members.update(trip_id=trip.pk)


class Migration(migrations.Migration):
    dependencies = [('driving', '0009_drivingsession_end_reason_alter_drivingshift_end_at_and_more')]
    operations = [migrations.RunPython(link_open_sessions, migrations.RunPython.noop)]
