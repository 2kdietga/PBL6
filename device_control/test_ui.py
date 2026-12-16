from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from vehicles.models import Device, Vehicle, VehicleType
from .models import AIConfig, DeviceConnection, WorkerHealth
from .protocol import defaults


class DevicePageTests(TestCase):
    def setUp(self):
        self.client.force_login(User.objects.create_user('device-ui-admin', role='ADMIN'))
        kind = VehicleType.objects.create(name='Truck', category='TRUCK')
        self.devices = []
        for code, plate in [('R01', '43C-11111'), ('R02', '43C-22222')]:
            vehicle = Vehicle.objects.create(vehicle_type=kind, license_plate=plate)
            self.devices.append(Device.objects.create(device_code=code, name=f'Camera {code}', vehicle=vehicle))
        now = timezone.now()
        WorkerHealth.objects.create(pk=1, connected=True, last_seen_at=now, connected_at=now - timedelta(minutes=5))
        DeviceConnection.objects.create(device=self.devices[0], connection_state='online', last_heartbeat_at=now, ai_running=True)
        DeviceConnection.objects.create(device=self.devices[1], connection_state='offline')

    def test_connection_filter_keeps_rows_available_for_status_updates(self):
        response = self.client.get(reverse('frontend:devices'), {'connection': 'Online'})
        self.assertEqual(response.context['visible_count'], 1)
        self.assertEqual(len(response.context['rows']), 2)
        self.assertContains(response, f'<tr data-device-id="{self.devices[1].pk}" hidden>')
        self.assertEqual({item['label']: item['count'] for item in response.context['connection_counts']},
                         {'Online': 1, 'Offline': 1, 'Mất tín hiệu': 0, 'Không xác định': 0})

    def test_search_and_poll_use_the_same_device_scope(self):
        query = {'q': '22222', 'connection': 'Online'}
        response = self.client.get(reverse('frontend:devices'), query)
        self.assertEqual(response.context['visible_count'], 0)
        self.assertEqual([row['id'] for row in response.context['rows']], [self.devices[1].pk])
        polled = self.client.get(reverse('frontend:iot-status'), query).json()
        self.assertEqual([row['id'] for row in polled['devices']], [self.devices[1].pk])
        self.assertEqual(sum(item['count'] for item in response.context['connection_counts']), 1)

    def test_configuration_post_stays_in_configuration_and_preserves_errors(self):
        detail = reverse('frontend:iot-detail', args=[self.devices[0].pk])
        response = self.client.post(detail, {'version': 0, **defaults()})
        self.assertRedirects(response, detail + '#configuration')
        response = self.client.post(detail, {'version': 1, **defaults(), 'OBJECT_CONF': 9})
        self.assertContains(response, 'data-initial="configuration"')
        self.assertContains(response, 'value="9"')
        self.assertEqual(AIConfig.objects.get(device=self.devices[0]).parameters['OBJECT_CONF'], 0.3)

    def test_device_setup_has_its_own_form_and_returns_validation_errors(self):
        edit = reverse('frontend:edit', args=['devices', self.devices[0].pk])
        response = self.client.get(edit)
        self.assertTemplateUsed(response, 'device_control/form.html')
        self.assertContains(response, reverse('frontend:iot-detail', args=[self.devices[0].pk]))
        response = self.client.post(edit, {'device_code': 'R01', 'name': '', 'vehicle': self.devices[0].vehicle_id, 'status': 'OFFLINE'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors)
        self.devices[0].refresh_from_db()
        self.assertEqual(self.devices[0].name, 'Camera R01')

    def test_websocket_camera_ui_keeps_old_http_protocol_routes_unavailable(self):
        detail = self.client.get(reverse('frontend:iot-detail', args=[self.devices[0].pk]))
        self.assertContains(detail, 'live-camera')
        self.assertContains(detail, 'Xem trực tiếp')
        self.assertContains(detail, f'/ws/livecam/view/{self.devices[0].pk}/')
        listing = self.client.get(reverse('frontend:devices'))
        self.assertNotContains(listing, 'Mở camera')
        for path in (f'/iot/{self.devices[0].pk}/live/', f'/iot/{self.devices[0].pk}/live/frame/',
                     '/api/v1/device/live/state/', '/api/v1/device/live/frame/',
                     '/api/v1/device/live/grant/', '/media/auth/'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
                self.assertEqual(self.client.post(path, {}).status_code, 404)
