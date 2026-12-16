import json
from datetime import date, timedelta
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

import cloudinary.api
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from accounts.models import User, DriverProfile
from driving.models import DrivingSession
from vehicles.models import Device, Vehicle, VehicleType, DriverVehicleAssignment
from .models import Violation, ViolationType, Evidence, VideoUpload


class VideoEventFixture:
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user('pi-driver')
        driver = DriverProfile.objects.create(user=self.user, full_name='Driver',
            date_of_birth=date(1990, 1, 1), phone='123', address='City')
        kind = VehicleType.objects.create(name='Truck', category='TRUCK')
        vehicle = Vehicle.objects.create(vehicle_type=kind, license_plate='PI-TEST')
        self.device = Device.objects.create(vehicle=vehicle, device_code='R01', name='Pi',
            api_key_hash=make_password('secret'), api_key_digest=sha256(b'secret').hexdigest())
        assignment = DriverVehicleAssignment.objects.create(driver=driver, vehicle=vehicle,
            start_at=timezone.now() - timedelta(hours=2))
        self.session = DrivingSession.objects.create(assignment=assignment, source_device=self.device,
            started_at=timezone.now() - timedelta(hours=1))
        ViolationType.objects.create(code='DROWSINESS', name='Buồn ngủ')
        self.url = reverse('device-api:violation-record')
        self.headers = {'HTTP_AUTHORIZATION': 'Bearer secret'}
        self.detected = timezone.now() - timedelta(seconds=15)
        self.payload = dict(event_id=str(uuid4()), session_id=self.session.pk,
            violation_code='DROWSINESS', detected_at=self.detected.isoformat(), confidence=0.94)
        self.lookup = self.enterContext(patch('violations.video_api.cloudinary.api.resource', side_effect=self.asset))

    def video(self, event_id=None, detected=None, **extra):
        detected = detected or self.detected
        return {'public_id': f"savelife/violation-videos/R01/{event_id or self.payload['event_id']}",
                'started_at': (detected - timedelta(seconds=5)).isoformat(),
                'ended_at': (detected + timedelta(seconds=10)).isoformat(), **extra}

    def asset(self, public_id=None, **kwargs):
        return {'public_id': public_id or self.video()['public_id'], 'resource_type': 'video',
                'type': kwargs.get('type', 'upload'), 'format': 'mp4', 'duration': 15,
                'bytes': 1500000, 'video': {'codec': 'h264'},
                'secure_url': 'https://res.cloudinary.com/test/video/upload/clip.mp4'}

    def send(self, **overrides):
        data = {**self.payload, **overrides}
        try:
            detected = parse_datetime(data['detected_at']) or self.detected
        except (ValueError, TypeError):
            detected = self.detected
        data.setdefault('video', self.video(data['event_id'], detected))
        return self.client.post(self.url, json.dumps(data), content_type='application/json', **self.headers)


@override_settings(DEVICE_API_REQUIRE_HTTPS=False, CLOUDINARY={'cloud_name': 'test', 'api_key': 'key', 'api_secret': 'secret'})
class DeviceViolationTests(VideoEventFixture, TestCase):
    def test_direct_video_event_retry_and_reviewed_retry(self):
        response = self.send()
        self.assertEqual(response.status_code, 201, response.content)
        violation = Violation.objects.get()
        evidence = Evidence.objects.get()
        self.assertEqual((violation.status, violation.severity), ('PENDING', 'MEDIUM'))
        self.assertEqual(violation.source_device, self.device)
        self.assertEqual(violation.session, self.session)
        self.assertEqual(evidence.type, 'VIDEO')
        self.assertFalse(evidence.authenticated)
        self.assertEqual(response.json()['data']['evidence_id'], evidence.pk)
        self.assertEqual(VideoUpload.objects.get().state, 'ready')
        self.assertEqual(self.send().json()['code'], 'EVENT_ALREADY_RECORDED')
        violation.status = 'APPROVED'
        violation.violation_type = ViolationType.objects.create(code='PHONE_USE', name='Phone')
        violation.save()
        self.assertEqual(self.send().json()['data']['status'], 'APPROVED')
        self.assertEqual(Violation.objects.get().violation_type.code, 'PHONE_USE')
        self.assertEqual((Violation.objects.count(), Evidence.objects.count()), (1, 1))
        self.lookup.assert_called_once()

    def test_invalid_token_and_wrong_session_owner(self):
        self.headers['HTTP_AUTHORIZATION'] = 'Bearer wrong'
        self.assertEqual(self.send().status_code, 401)
        self.headers['HTTP_AUTHORIZATION'] = 'Bearer secret'
        DrivingSession.objects.filter(pk=self.session.pk).update(source_device=None)
        self.assertEqual(self.send().status_code, 404)
        self.lookup.assert_not_called()

    def test_reject_invalid_metadata_and_removed_image_protocol(self):
        cases = [({'confidence': float('nan')}, 400), ({'confidence': True}, 400),
            ({'confidence': 1.1}, 400), ({'event_id': 'bad'}, 400), ({'session_id': -1}, 400),
            ({'session_id': True}, 400), ({'session_id': '1'}, 400),
            ({'detected_at': '2026-01-01T00:00:00'}, 400), ({'status': 'APPROVED'}, 400),
            ({'violation_code': 'UNKNOWN'}, 422), ({'video': None}, 400),
            ({'detected_at': (timezone.now() + timedelta(minutes=4)).isoformat()}, 422),
            ({'detected_at': (timezone.now() - timedelta(hours=2)).isoformat()}, 422)]
        for data, status in cases:
            with self.subTest(data=data):
                self.assertEqual(self.send(**data).status_code, status)
        response = self.client.post(self.url, {**self.payload,
            'image': SimpleUploadedFile('event.jpg', b'jpeg', 'image/jpeg')}, **self.headers)
        self.assertEqual(response.json()['code'], 'JSON_REQUIRED')
        for body in ('null', '[]', '{}', '{"event_id":1,"event_id":2}', 'bad'):
            self.assertEqual(self.client.post(self.url, body, content_type='application/json', **self.headers).status_code, 400)
        self.assertEqual(self.client.post(self.url, ' ' * 8193, content_type='application/json', **self.headers).status_code, 413)
        self.assertFalse(Violation.objects.exists())
        self.lookup.assert_not_called()

    def test_ended_session_and_maintenance_accept_delayed_video(self):
        DrivingSession.objects.filter(pk=self.session.pk).update(ended_at=timezone.now() - timedelta(minutes=4), status='ENDED')
        self.assertEqual(self.send().status_code, 422)
        self.device.status = 'MAINTENANCE'
        self.device.save()
        self.assertEqual(self.send(detected_at=(timezone.now() - timedelta(minutes=5)).isoformat()).status_code, 201)

    def test_event_clock_skew_boundaries(self):
        now = timezone.now()
        start, end = now - timedelta(minutes=10), now - timedelta(minutes=5)
        DrivingSession.objects.filter(pk=self.session.pk).update(started_at=start, ended_at=end, status='ENDED')
        for detected, expected in [(start - timedelta(seconds=180), 201), (start - timedelta(seconds=181), 422),
                                   (end + timedelta(seconds=180), 201), (end + timedelta(seconds=181), 422)]:
            self.assertEqual(self.send(event_id=str(uuid4()), detected_at=detected.isoformat()).status_code, expected)
        DrivingSession.objects.filter(pk=self.session.pk).update(ended_at=None, status='STARTED')
        with patch('violations.device_api.timezone.now', return_value=now):
            # Keep clip end at detected_at for the positive future-time boundary.
            for seconds, expected in [(180, 201), (181, 422), (-86401, 422)]:
                detected = now + timedelta(seconds=seconds)
                event_id = str(uuid4())
                video = self.video(event_id, detected, ended_at=detected.isoformat(),
                                   started_at=(detected - timedelta(seconds=15)).isoformat())
                self.assertEqual(self.send(event_id=event_id, detected_at=detected.isoformat(), video=video).status_code, expected)

    def test_remote_or_database_failure_leaves_no_partial_record(self):
        self.lookup.side_effect = RuntimeError('offline')
        self.assertEqual(self.send().json()['code'], 'STORAGE_UNAVAILABLE')
        self.assertFalse(Violation.objects.exists())
        self.lookup.side_effect = self.asset
        with patch('violations.device_api.Evidence.objects.create', side_effect=IntegrityError('failed')):
            self.assertEqual(self.send().json()['code'], 'DATABASE_UNAVAILABLE')
        self.assertFalse(Violation.objects.exists())
        self.assertFalse(VideoUpload.objects.exists())
        self.assertEqual(self.send().status_code, 201)

    def test_revoked_key_during_verification(self):
        def revoke(*args, **kwargs):
            Device.objects.filter(pk=self.device.pk).update(api_key_digest=None)
            return self.asset(*args, **kwargs)
        self.lookup.side_effect = revoke
        self.assertEqual(self.send().status_code, 401)
        self.assertFalse(Violation.objects.exists())

    def test_conflicting_retry_cannot_replace_video_or_detection(self):
        self.send()
        self.assertEqual(self.send(confidence=0.5).json()['code'], 'EVENT_CONFLICT')
        self.assertEqual(self.send(video=self.video(started_at=(self.detected - timedelta(seconds=6)).isoformat())).status_code, 409)
        self.assertEqual(self.send(video=self.video(delivery_type='authenticated')).status_code, 409)
        self.assertEqual(Evidence.objects.count(), 1)
        self.lookup.assert_called_once()

    def test_database_uniqueness(self):
        self.send()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Violation.objects.create(source_device=self.device, event_id=self.payload['event_id'],
                session=self.session, violation_type=ViolationType.objects.get(), detected_at=self.detected, severity='MEDIUM')

    def test_another_request_finishing_during_verification_does_not_duplicate(self):
        def concurrent(*args, **kwargs):
            self.lookup.side_effect = self.asset
            self.assertEqual(self.send().status_code, 201)
            return self.asset(*args, **kwargs)
        self.lookup.side_effect = concurrent
        self.assertEqual(self.send().json()['code'], 'EVENT_ALREADY_RECORDED')
        self.assertEqual((Violation.objects.count(), Evidence.objects.count(), VideoUpload.objects.count()), (1, 1, 1))

    def test_acknowledged_event_can_be_retried_after_age_limit(self):
        self.assertEqual(self.send().status_code, 201)
        with patch('violations.device_api.timezone.now', return_value=timezone.now() + timedelta(days=2)):
            self.assertEqual(self.send().json()['code'], 'EVENT_ALREADY_RECORDED')
        self.lookup.assert_called_once()
