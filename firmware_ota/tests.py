import hashlib
import io
import json
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from vehicles.device_keys import replace_key
from vehicles.models import Device, Vehicle, VehicleType
from .models import DeviceSoftware, DeviceUpdate, SoftwareRelease
from .services import create_update, prune_releases, publish_updates, record_status, review_release


def zip_bytes():
    content = io.BytesIO()
    with zipfile.ZipFile(content, 'w') as archive:
        archive.writestr('app/main.py', 'print("new release")\n')
    return content.getvalue()


@override_settings(DEVICE_API_REQUIRE_HTTPS=False, SECURE_SSL_REDIRECT=False)
class OTATests(TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.settings_override = override_settings(OTA_ROOT=Path(self.directory.name))
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.tech = User.objects.create_user('tech', password='example-password', role='TECHNICIAN')
        self.admin = User.objects.create_user('reviewer', role='ADMIN')
        self.driver = User.objects.create_user('driver', role='USER')
        kind = VehicleType.objects.create(name='Truck', category='TRUCK')
        self.devices = []
        self.headers = []
        for number in range(2):
            vehicle = Vehicle.objects.create(vehicle_type=kind, license_plate=f'OTA-{number}')
            device = Device.objects.create(vehicle=vehicle, device_code=f'R0{number + 1}', name='Pi')
            token = replace_key(device)
            self.devices.append(device)
            self.headers.append({'HTTP_AUTHORIZATION': f'Bearer {token}'})

    def release(self, version='1.0', approved=False):
        content = zip_bytes()
        release = SoftwareRelease(version=version, notes='Updated AI', uploaded_by=self.tech,
                                  size_bytes=len(content), sha256=hashlib.sha256(content).hexdigest())
        release.artifact.save('release.zip', ContentFile(content))
        if approved:
            review_release(release.pk, self.admin, True, 'OK')
            release.refresh_from_db()
        return release

    def report(self, update, payload, device=0):
        return self.client.post(reverse('ota-device-status', args=[update.pk]), json.dumps(payload),
                                content_type='application/json', **self.headers[device])

    def test_technician_lands_only_in_ota_and_cannot_visit_driver_or_admin_pages(self):
        response = self.client.post(reverse('frontend:login'), {'username': 'tech', 'password': 'example-password', 'next': '/drivers/'})
        self.assertRedirects(response, reverse('frontend:ota'))
        for url in ('/profile/', '/devices/', '/drivers/', '/admin/', '/api/v1/device/context/'):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        response = self.client.get(reverse('frontend:ota'))
        self.assertContains(response, 'Nhân viên kỹ thuật')
        self.assertNotContains(response, 'Hồ sơ cá nhân')
        self.assertEqual(self.client.get('/password/change/').status_code, 200)

    def test_upload_freezes_zip_and_digest_without_creating_deployment(self):
        self.client.force_login(self.tech)
        content = zip_bytes()
        response = self.client.post(reverse('frontend:ota-upload'), {
            'version': '1.1', 'notes': 'Fix camera',
            'artifact': SimpleUploadedFile('app.zip', content, 'application/zip')})
        release = SoftwareRelease.objects.get()
        self.assertRedirects(response, reverse('frontend:ota-detail', args=[release.pk]))
        self.assertEqual(release.sha256, hashlib.sha256(content).hexdigest())
        self.assertEqual(release.status, 'pending')
        self.assertTrue(release.artifact_available)
        self.assertFalse(DeviceUpdate.objects.exists())
        self.assertEqual(self.client.post(reverse('frontend:ota-review', args=[release.pk]), {'action': 'approve'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('frontend:ota-deploy', args=[release.pk]), {'device': self.devices[0].pk}).status_code, 403)

    def test_invalid_oversized_duplicate_uploads_and_driver_are_rejected(self):
        self.release()
        self.client.force_login(self.tech)
        for version, body in [('1.0', zip_bytes()), ('2.0', b'not a zip')]:
            response = self.client.post(reverse('frontend:ota-upload'), {'version': version, 'notes': 'Fix', 'artifact': SimpleUploadedFile('app.zip', body)})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['form'].errors)
        with override_settings(OTA_MAX_BYTES=1):
            response = self.client.post(reverse('frontend:ota-upload'), {'version': '2.1', 'notes': 'Fix', 'artifact': SimpleUploadedFile('app.zip', zip_bytes())})
            self.assertTrue(response.context['form'].errors)
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(reverse('frontend:ota')).status_code, 403)
        self.assertEqual(SoftwareRelease.objects.count(), 1)

    def test_review_does_not_deploy_and_pending_cannot_be_deployed(self):
        release = self.release()
        with self.assertRaises(ValidationError):
            create_update(release.pk, self.devices[0].pk, self.admin)
        self.client.force_login(self.admin)
        self.client.post(reverse('frontend:ota-review', args=[release.pk]), {'action': 'approve'})
        release.refresh_from_db()
        self.assertEqual(release.status, 'approved')
        self.assertFalse(DeviceUpdate.objects.exists())
        self.client.post(reverse('frontend:ota-deploy', args=[release.pk]), {'device': self.devices[0].pk})
        self.assertEqual(DeviceUpdate.objects.get().status, 'pending')

    def test_review_is_one_time_and_uploader_cannot_self_approve(self):
        release = self.release()
        with self.assertRaises(ValidationError):
            review_release(release.pk, self.tech, True, '')
        review_release(release.pk, self.admin, False, 'Fix packaging')
        with self.assertRaises(ValidationError):
            review_release(release.pk, self.admin, True, '')
        release.refresh_from_db()
        self.assertFalse(release.artifact)

    def test_one_active_update_per_pi_but_other_pi_is_independent(self):
        release = self.release(approved=True)
        create_update(release.pk, self.devices[0].pk, self.admin)
        with self.assertRaises(ValidationError):
            create_update(release.pk, self.devices[0].pk, self.admin)
        create_update(release.pk, self.devices[1].pk, self.admin)
        self.assertEqual(DeviceUpdate.objects.count(), 2)

    def test_authenticated_pi_can_recover_pending_and_download_same_file(self):
        release = self.release(approved=True)
        update = create_update(release.pk, self.devices[0].pk, self.admin)
        path = reverse('ota-device-pending')
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertIsNone(self.client.get(path, **self.headers[1]).json()['data'])
        data = self.client.get(path, **self.headers[0]).json()['data']
        self.assertEqual(data['deployment_id'], str(update.pk))
        self.assertEqual(data['sha256'], release.sha256)
        self.assertEqual(self.client.get(data['download_path'], **self.headers[1]).status_code, 404)
        response = self.client.get(data['download_path'], **self.headers[0])
        self.assertEqual(hashlib.sha256(b''.join(response.streaming_content)).hexdigest(), release.sha256)
        response.close()
        update.refresh_from_db()
        self.assertEqual(update.status, 'pending')

    def test_success_requires_healthy_running_target_and_cannot_be_overwritten(self):
        release = self.release(approved=True)
        update = create_update(release.pk, self.devices[0].pk, self.admin)
        self.assertEqual(self.report(update, {'status': 'succeeded', 'running_version': release.version}).status_code, 409)
        self.assertEqual(self.report(update, {'status': 'succeeded', 'running_version': 'wrong', 'healthy': True}).status_code, 409)
        payload = {'status': 'succeeded', 'running_version': release.version, 'healthy': True}
        self.assertEqual(self.report(update, payload).status_code, 200)
        self.assertEqual(self.report(update, payload).status_code, 200)
        self.assertEqual(self.report(update, {'status': 'downloading'}).status_code, 409)
        self.assertEqual(DeviceSoftware.objects.get(device=self.devices[0]).running_version, release.version)
        self.assertIsNone(self.client.get(reverse('ota-device-pending'), **self.headers[0]).json()['data'])
        self.assertEqual(self.client.get(reverse('ota-device-download', args=[update.pk]), **self.headers[0]).status_code, 409)

    def test_reports_are_scoped_and_malformed_payloads_rejected(self):
        release = self.release(approved=True)
        update = create_update(release.pk, self.devices[0].pk, self.admin)
        self.assertEqual(self.report(update, {'status': 'failed'}, device=1).status_code, 404)
        for payload in ([], {'status': []}, {'status': 'unknown'}, {'status': 'failed', 'error': 123}):
            self.assertIn(self.report(update, payload).status_code, (400, 409))
        self.assertEqual(self.report(update, {'status': 'failed', 'error': 'x' * 9000}).status_code, 413)
        self.assertEqual(self.report(update, {'status': 'installing'}).status_code, 200)
        self.assertEqual(self.report(update, {'status': 'downloading'}).status_code, 409)

    def test_rollback_preserves_actual_version_and_allows_retry(self):
        release = self.release(approved=True)
        DeviceSoftware.objects.create(device=self.devices[0], running_version='0.9')
        update = create_update(release.pk, self.devices[0].pk, self.admin)
        payload = {'status': 'rolled_back', 'running_version': '0.9', 'healthy': True, 'error': 'health check failed'}
        self.assertEqual(self.report(update, payload).status_code, 200)
        self.assertEqual(DeviceSoftware.objects.get(device=self.devices[0]).running_version, '0.9')
        self.assertIsNotNone(create_update(release.pk, self.devices[0].pk, self.admin))

    def test_lost_local_file_is_visible_and_not_deployed_or_downloaded(self):
        release = self.release(approved=True)
        update = create_update(release.pk, self.devices[0].pk, self.admin)
        release.artifact.storage.delete(release.artifact.name)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('frontend:ota-detail', args=[release.pk]))
        self.assertContains(response, 'File ZIP không còn trên server')
        self.assertEqual(self.client.get(reverse('frontend:ota-download', args=[release.pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse('ota-device-pending'), **self.headers[0]).json()['code'], 'OTA_FILE_MISSING')
        self.assertEqual(self.client.get(reverse('ota-device-download', args=[update.pk]), **self.headers[0]).status_code, 409)
        self.assertEqual(self.report(update, {'status': 'failed', 'error': 'artifact missing'}).status_code, 200)
        with self.assertRaises(ValidationError):
            create_update(release.pk, self.devices[1].pk, self.admin)

    def test_retention_keeps_two_approved_files_and_history(self):
        first, second, third = [self.release(f'1.{n}', approved=True) for n in range(3)]
        # Windows clock resolution can give all three reviews the same timestamp.
        reviewed_at = timezone.now()
        for index, release in enumerate((first, second, third)):
            SoftwareRelease.objects.filter(pk=release.pk).update(reviewed_at=reviewed_at + timedelta(seconds=index))
        with self.captureOnCommitCallbacks(execute=True):
            prune_releases()
        first.refresh_from_db()
        self.assertFalse(first.artifact)
        self.assertTrue(second.artifact_available)
        self.assertTrue(third.artifact_available)
        self.assertEqual(SoftwareRelease.objects.count(), 3)

    def test_retention_never_deletes_an_active_download_or_installed_release(self):
        first = self.release('1.0', approved=True)
        update = create_update(first.pk, self.devices[0].pk, self.admin)
        self.release('1.1', approved=True)
        self.release('1.2', approved=True)
        prune_releases()
        first.refresh_from_db()
        self.assertTrue(first.artifact_available)
        record_status(self.devices[0].pk, update.pk, {'status': 'succeeded', 'running_version': '1.0', 'healthy': True})
        prune_releases()
        first.refresh_from_db()
        self.assertTrue(first.artifact_available)

    def test_mqtt_notification_retries_and_puback_does_not_mean_installed(self):
        release = self.release(approved=True)
        update = create_update(release.pk, self.devices[0].pk, self.admin)
        client = Mock()
        info = Mock(rc=0)
        info.is_published.return_value = False
        client.publish.return_value = info
        pending = {}
        publish_updates(client, pending)
        topic, payload = client.publish.call_args.args
        self.assertEqual(topic, 'savelife/R01/ota/desired')
        self.assertEqual(json.loads(payload)['deployment_id'], str(update.pk))
        self.assertEqual(client.publish.call_args.kwargs, {'qos': 1, 'retain': False})
        info.is_published.return_value = True
        publish_updates(client, pending)
        update.refresh_from_db()
        self.assertIsNotNone(update.last_notified_at)
        self.assertEqual(update.status, 'pending')
        DeviceUpdate.objects.filter(pk=update.pk).update(last_notified_at=timezone.now() - timedelta(seconds=31))
        publish_updates(client, pending)
        self.assertEqual(client.publish.call_count, 2)
        publish_updates(client, pending, replay=True)
        self.assertEqual(client.publish.call_count, 3)
