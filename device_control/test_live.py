import json
from datetime import timedelta
from hashlib import sha256
from unittest.mock import Mock

from django.contrib.auth.hashers import make_password
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from vehicles.models import Device, Vehicle, VehicleType
from .live import publish_demand
from .models import LiveStream, LiveViewer
from .services import handle_message


@override_settings(DEVICE_API_REQUIRE_HTTPS=False, MEDIA_WEBRTC_URL='https://media.example.com', MEDIA_PUBLISH_URL='rtsps://media.example.com:8322')
class LiveTests(TestCase):
    def setUp(self):
        kind = VehicleType.objects.create(name='Truck', category='TRUCK')
        vehicle = Vehicle.objects.create(vehicle_type=kind, license_plate='LIVE-1')
        self.device = Device.objects.create(vehicle=vehicle, device_code='R01', name='Pi',
            api_key_hash=make_password('secret'), api_key_digest=sha256(b'secret').hexdigest())
        self.admin = User.objects.create_user('admin', role='ADMIN')
        self.client.force_login(self.admin)
        self.url = f'/iot/{self.device.pk}/live/'

    def auth(self, token, action='read', path='devices/R01'):
        return self.client.post('/media/auth/', json.dumps({'token': token, 'action': action, 'path': path}), content_type='application/json')

    def test_viewer_scope_expiry_and_stop(self):
        grant = self.client.post(self.url).json()
        self.assertEqual(self.auth(grant['token']).status_code, 200)
        self.assertIn('expireAt', self.auth(grant['token']).json())
        self.assertEqual(self.auth(grant['token'], path='devices/R02').status_code, 401)
        self.assertEqual(self.auth(grant['token'], action='publish').status_code, 401)
        self.client.post(self.url, {'viewer_id': grant['viewer_id'], 'action': 'stop'})
        self.assertEqual(self.auth(grant['token']).status_code, 401)

    def test_expired_renewal_rejected(self):
        grant = self.client.post(self.url).json()
        LiveViewer.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.post(self.url, {'viewer_id': grant['viewer_id']}).status_code, 410)
        self.assertEqual(self.auth(grant['token']).status_code, 401)

    def test_new_demand_rotates_request_id_after_last_viewer_stops(self):
        first = self.client.post(self.url).json()
        old_id = LiveStream.objects.get().request_id
        self.client.post(self.url, {'viewer_id': first['viewer_id'], 'action': 'stop'})
        self.client.post(self.url)
        self.assertNotEqual(LiveStream.objects.get().request_id, old_id)
        raw = json.dumps({'device_id': 'R01', 'request_id': str(old_id), 'state': 'stopped'}).encode()
        self.assertFalse(handle_message('savelife/R01/live/reported', raw))

    def test_non_admin_and_viewer_ownership(self):
        grant = self.client.post(self.url).json()
        other = User.objects.create_user('other', role='ADMIN')
        self.client.force_login(other)
        self.assertEqual(self.client.post(self.url, {'viewer_id': grant['viewer_id']}).status_code, 404)
        other.role = 'USER'
        other.save()
        self.assertEqual(self.client.post(self.url).status_code, 403)

    def test_shared_demand_and_report(self):
        first = self.client.post(self.url).json()
        self.client.post(self.url)
        self.client.post(self.url, {'viewer_id': first['viewer_id'], 'action': 'stop'})
        client = Mock()
        client.publish.return_value.rc = 0
        publish_demand(client, timezone.now())
        self.assertEqual(json.loads(client.publish.call_args.args[1])['action'], 'start')
        self.assertFalse(client.publish.call_args.kwargs['retain'])
        stream = LiveStream.objects.get()
        raw = json.dumps({'device_id': 'R01', 'request_id': str(stream.request_id), 'state': 'streaming'}).encode()
        self.assertFalse(handle_message('savelife/R01/live/reported', raw, True))
        self.assertTrue(handle_message('savelife/R01/live/reported', raw))
        LiveViewer.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        publish_demand(client, timezone.now() + timedelta(seconds=11))
        self.assertEqual(json.loads(client.publish.call_args.args[1])['action'], 'stop')

    def test_publish_grant_and_revocation(self):
        headers = {'HTTP_AUTHORIZATION': 'Bearer secret'}
        self.assertEqual(self.client.get('/api/v1/device/live/grant/', **headers).status_code, 409)
        self.client.post(self.url)
        grant = self.client.get('/api/v1/device/live/grant/', **headers).json()['data']
        self.assertEqual(self.auth(grant['password'], action='publish').status_code, 200)
        Device.objects.filter(pk=self.device.pk).update(api_key_digest=None)
        self.assertEqual(self.auth(grant['password'], action='publish').status_code, 401)

    def test_fail_closed(self):
        for body in ('null', '[]', '{}', 'invalid'):
            self.assertEqual(self.client.post('/media/auth/', body, content_type='application/json').status_code, 401)
        with override_settings(MEDIA_WEBRTC_URL=''):
            self.assertEqual(self.client.post(self.url).status_code, 503)

    def test_template(self):
        response = self.client.get(f'/iot/{self.device.pk}/')
        self.assertContains(response, 'live-camera.js')
