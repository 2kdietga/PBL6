import json
from datetime import date, timedelta
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.hashers import make_password
from django.test import TestCase, override_settings
from django.utils import timezone
from accounts.models import User, DriverProfile
from driving.models import DrivingSession
from vehicles.models import Device, Vehicle, VehicleType, DriverVehicleAssignment
from .models import Violation, ViolationType, Evidence, VideoUpload


@override_settings(DEVICE_API_REQUIRE_HTTPS=False, CLOUDINARY={'cloud_name': 'test', 'api_key': 'key', 'api_secret': 'secret'})
class VideoTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('driver')
        driver = DriverProfile.objects.create(user=self.user, full_name='Driver', date_of_birth=date(1990, 1, 1), phone='123', address='City')
        kind = VehicleType.objects.create(name='Truck', category='TRUCK')
        vehicle = Vehicle.objects.create(vehicle_type=kind, license_plate='VIDEO-1')
        self.device = Device.objects.create(vehicle=vehicle, device_code='R01', name='Pi', api_key_hash=make_password('secret'), api_key_digest=sha256(b'secret').hexdigest())
        assignment = DriverVehicleAssignment.objects.create(driver=driver, vehicle=vehicle, start_at=timezone.now() - timedelta(hours=2))
        session = DrivingSession.objects.create(assignment=assignment, source_device=self.device, started_at=timezone.now() - timedelta(hours=1))
        kind = ViolationType.objects.create(code='DROWSINESS', name='Drowsy')
        self.event = Violation.objects.create(session=session, source_device=self.device, event_id=uuid4(), violation_type=kind, severity='MEDIUM', detected_at=timezone.now() - timedelta(seconds=15))
        self.base = f'/api/v1/device/violations/{self.event.event_id}/video/'
        self.headers = {'HTTP_AUTHORIZATION': 'Bearer secret'}
        self.data = {'started_at': (self.event.detected_at - timedelta(seconds=5)).isoformat(), 'ended_at': (self.event.detected_at + timedelta(seconds=10)).isoformat()}

    def initiate(self, data=None):
        return self.client.post(self.base + 'initiate/', json.dumps(self.data if data is None else data), content_type='application/json', **self.headers)

    def complete(self):
        return self.client.post(self.base + 'complete/', data='', content_type='application/octet-stream', **self.headers)

    def asset(self, **extra):
        return {'public_id': VideoUpload.objects.get().public_id, 'resource_type': 'video', 'type': 'authenticated', 'format': 'mp4', 'duration': 15, 'bytes': 1500000, 'video': {'codec': 'h264'}, 'secure_url': 'https://res.cloudinary.com/test/video/authenticated/file.mp4', **extra}

    def test_upload_retry_complete_and_private_playback(self):
        first = self.initiate()
        self.assertEqual(first.status_code, 200, first.content)
        fields = first.json()['data']['fields']
        self.assertEqual(fields['type'], 'authenticated')
        self.assertNotIn('api_secret', fields)
        self.assertEqual(self.initiate().json()['data']['fields']['public_id'], fields['public_id'])
        with patch('violations.video_api.cloudinary.api.resource', return_value=self.asset()) as lookup:
            self.assertEqual(self.complete().json()['code'], 'VIDEO_READY')
            self.assertEqual(self.complete().json()['code'], 'VIDEO_READY')
            lookup.assert_called_once()
        self.assertEqual(Evidence.objects.count(), 1)
        self.assertEqual(self.initiate().json()['code'], 'VIDEO_READY')
        evidence = Evidence.objects.get()
        self.client.force_login(self.user)
        self.assertContains(self.client.get(f'/violations/{self.event.pk}/'), evidence.safe_url)
        self.assertEqual(self.client.get(evidence.safe_url).status_code, 302)
        other = User.objects.create_user('other')
        self.client.force_login(other)
        self.assertEqual(self.client.get(evidence.safe_url).status_code, 404)

    def test_auth_ownership_and_immutable_clip(self):
        self.headers = {'HTTP_AUTHORIZATION': 'Bearer wrong'}
        self.assertEqual(self.initiate().status_code, 401)
        self.headers = {'HTTP_AUTHORIZATION': 'Bearer secret'}
        self.initiate()
        changed = {**self.data, 'started_at': (self.event.detected_at - timedelta(seconds=6)).isoformat()}
        self.assertEqual(self.initiate(changed).status_code, 409)
        Violation.objects.filter(pk=self.event.pk).update(source_device=None)
        self.assertEqual(self.complete().status_code, 404)

    def test_reject_bad_metadata(self):
        for data in ({}, {'started_at': 'bad', 'ended_at': 'bad'}, {**self.data, 'ended_at': self.data['started_at']}, {**self.data, 'url': 'https://evil.example/video.mp4'}):
            self.assertEqual(self.initiate(data).status_code, 400)
        self.assertFalse(VideoUpload.objects.exists())

    def test_reject_invalid_remote_asset(self):
        self.initiate()
        for changes in ({'duration': float('nan')}, {'bytes': 30 * 1024 * 1024}, {'format': 'avi'}, {'video': {'codec': 'hevc'}}, {'type': 'upload'}):
            with patch('violations.video_api.cloudinary.api.resource', return_value=self.asset(**changes)):
                self.assertEqual(self.complete().status_code, 422)
        self.assertFalse(Evidence.objects.exists())

    def test_storage_failure_retry(self):
        self.initiate()
        with patch('violations.video_api.cloudinary.api.resource', side_effect=RuntimeError('offline')):
            self.assertEqual(self.complete().status_code, 503)
        self.assertEqual(VideoUpload.objects.get().state, 'pending')

    def test_revoke_key_during_remote_verification(self):
        self.initiate()
        asset = self.asset()
        def revoke(*args, **kwargs):
            Device.objects.filter(pk=self.device.pk).update(api_key_digest=None)
            return asset
        with patch('violations.video_api.cloudinary.api.resource', side_effect=revoke):
            self.assertEqual(self.complete().status_code, 401)
        self.assertFalse(Evidence.objects.exists())
