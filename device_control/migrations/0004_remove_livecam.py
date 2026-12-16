from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('device_control', '0003_livestream_liveviewer')]

    operations = [
        migrations.DeleteModel(name='LiveViewer'),
        migrations.DeleteModel(name='LiveStream'),
    ]
