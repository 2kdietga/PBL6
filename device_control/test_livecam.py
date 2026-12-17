"""Exercise real ASGI routing, session/key auth and bounded frame delivery."""
import asyncio
from contextlib import asynccontextmanager

from asgiref.sync import async_to_sync
from asgiref.testing import ApplicationCommunicator
from django.conf import settings
from django.test import TransactionTestCase

from accounts.models import User
from config.asgi import application
from vehicles.device_keys import replace_key
from vehicles.models import Device, Vehicle, VehicleType
from .livecam import MAX_FRAME, ROOMS


class LivecamTests(TransactionTestCase):
    def setUp(self):
        kind = VehicleType.objects.create(name='Truck', category='TRUCK')
        vehicle = Vehicle.objects.create(vehicle_type=kind, license_plate='43C-12345')
        self.device = Device.objects.create(device_code='PI01', name='Pi', vehicle=vehicle)
        self.key = replace_key(self.device)
        self.admin = User.objects.create_user('camera-admin', role='ADMIN')
        self.client.force_login(self.admin)
        self.cookie = (settings.SESSION_COOKIE_NAME + '=' +
                       self.client.cookies[settings.SESSION_COOKIE_NAME].value).encode()

    @asynccontextmanager
    async def socket(self, path, headers=()):
        app = ApplicationCommunicator(application, {
            'type': 'websocket', 'path': path, 'raw_path': path.encode(),
            'query_string': b'', 'headers': list(headers), 'subprotocols': [],
            'scheme': 'ws', 'server': ('localhost', 8000), 'client': ('127.0.0.1', 12345),
        })
        await app.send_input({'type': 'websocket.connect'})
        try:
            yield app
        finally:
            await app.send_input({'type': 'websocket.disconnect', 'code': 1000})
            await app.wait(timeout=2)

    def camera_headers(self, key=None):
        return [(b'authorization', ('Bearer ' + (key or self.key)).encode())]

    def viewer_headers(self, origin=b'http://localhost'):
        return [(b'cookie', self.cookie), (b'origin', origin)]

    def test_viewer_requires_admin_session_and_allowed_origin(self):
        async_to_sync(self.check_viewer_permissions)()

    async def check_viewer_permissions(self):
        path = f'/ws/livecam/view/{self.device.pk}/'
        for headers in ([(b'origin', b'http://localhost')], self.viewer_headers(b'https://evil.example')):
            async with self.socket(path, headers) as ws:
                self.assertEqual((await ws.receive_output())['type'], 'websocket.close')
        async with self.socket(path, self.viewer_headers()) as ws:
            self.assertEqual((await ws.receive_output())['type'], 'websocket.accept')

    def test_non_admin_cannot_view(self):
        user = User.objects.create_user('camera-driver', role='USER')
        self.client.force_login(user)
        self.cookie = (settings.SESSION_COOKIE_NAME + '=' + self.client.cookies[settings.SESSION_COOKIE_NAME].value).encode()
        async_to_sync(self.check_non_admin)()

    async def check_non_admin(self):
        async with self.socket(f'/ws/livecam/view/{self.device.pk}/', self.viewer_headers()) as ws:
            self.assertEqual((await ws.receive_output())['type'], 'websocket.close')

    def test_camera_key_and_device_scope(self):
        async_to_sync(self.check_camera_keys)()

    async def check_camera_keys(self):
        for code, key in [('PI01', 'wrong'), ('OTHER', self.key)]:
            async with self.socket(f'/ws/livecam/device/{code}/', self.camera_headers(key)) as ws:
                self.assertEqual((await ws.receive_output())['type'], 'websocket.close')

    def test_relay_latest_frame_and_stop_after_last_viewer(self):
        async_to_sync(self.check_relay)()
        self.assertEqual(ROOMS, {})

    async def check_relay(self):
        frame = b'\xff\xd8first\xff\xd9'
        async with self.socket('/ws/livecam/device/PI01/', self.camera_headers()) as camera:
            self.assertEqual((await camera.receive_output())['type'], 'websocket.accept')
            self.assertIn('false', (await camera.receive_output())['text'])
            async with self.socket('/ws/livecam/device/PI01/', self.camera_headers()) as duplicate:
                self.assertEqual((await duplicate.receive_output())['code'], 4409)
            async with self.socket(f'/ws/livecam/view/{self.device.pk}/', self.viewer_headers()) as viewer:
                self.assertEqual((await viewer.receive_output())['type'], 'websocket.accept')
                self.assertIn('true', (await camera.receive_output())['text'])
                consumer = next(iter(ROOMS[self.device.pk].viewers))
                original_send = consumer.send
                sending = asyncio.Event()
                release = asyncio.Event()

                async def slow_send(text_data=None, bytes_data=None, close=False):
                    if bytes_data == frame:
                        sending.set()
                        await release.wait()
                    await original_send(text_data=text_data, bytes_data=bytes_data, close=close)

                consumer.send = slow_send
                await camera.send_input({'type': 'websocket.receive', 'bytes': frame})
                await asyncio.wait_for(sending.wait(), timeout=1)
                # While a write is slow, frames 2 and 3 are replaced by frame 4.
                for marker in (b'second', b'third', b'newest'):
                    await camera.send_input({'type': 'websocket.receive', 'bytes': b'\xff\xd8' + marker + b'\xff\xd9'})
                    self.assertTrue(await camera.receive_nothing(timeout=.02))
                release.set()
                self.assertEqual((await viewer.receive_output())['bytes'], frame)
                self.assertEqual((await viewer.receive_output())['bytes'], b'\xff\xd8newest\xff\xd9')
                # Subsequent delivery continues without any viewer ACK.
                await camera.send_input({'type': 'websocket.receive', 'bytes': b'\xff\xd8next\xff\xd9'})
                self.assertEqual((await viewer.receive_output())['bytes'], b'\xff\xd8next\xff\xd9')
            self.assertIn('false', (await camera.receive_output())['text'])
            self.assertIsNone(ROOMS[self.device.pk].frame)

    def test_invalid_or_oversized_frame_closes_camera(self):
        async_to_sync(self.check_bad_frames)()

    async def check_bad_frames(self):
        for frame in (b'not jpeg', b'\xff\xd8' + b'x' * MAX_FRAME + b'\xff\xd9'):
            async with self.socket('/ws/livecam/device/PI01/', self.camera_headers()) as camera:
                await camera.receive_output()
                await camera.receive_output()
                await camera.send_input({'type': 'websocket.receive', 'bytes': frame})
                self.assertEqual((await camera.receive_output())['code'], 4400)

    def test_revoked_key_disconnects_existing_camera(self):
        async_to_sync(self.check_revocation)()

    def test_uvicorn_real_websocket_transport(self):
        import socket
        import threading
        import time
        import uvicorn
        from examples.raspberry_pi.livecam_client import LiveCamClient
        from websockets.sync.client import connect

        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(application, lifespan='off', log_level='error',
                                               ws_max_size=MAX_FRAME, ws_max_queue=2))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(server.started)
            base = f'ws://127.0.0.1:{port}'
            with connect(base + '/ws/livecam/device/PI01/', additional_headers={
                    'Authorization': 'Bearer ' + self.key}) as camera:
                self.assertIn('false', camera.recv(timeout=2))
                with connect(base + f'/ws/livecam/view/{self.device.pk}/', origin='http://localhost',
                             additional_headers={'Cookie': self.cookie.decode()}) as viewer:
                    self.assertIn('true', camera.recv(timeout=2))
                    camera.send(b'\xff\xd8real transport\xff\xd9')
                    self.assertEqual(viewer.recv(timeout=2), b'\xff\xd8real transport\xff\xd9')
                    camera.send(b'\xff\xd8second frame\xff\xd9')
                    self.assertEqual(viewer.recv(timeout=2), b'\xff\xd8second frame\xff\xd9')
                self.assertIn('false', camera.recv(timeout=2))
            # Exercise the provided Pi client; multiple frames need no ACKs.
            client = LiveCamClient(f'http://127.0.0.1:{port}', 'PI01', self.key)
            client.start()
            try:
                with connect(base + f'/ws/livecam/view/{self.device.pk}/', origin='http://localhost',
                             additional_headers={'Cookie': self.cookie.decode()}) as viewer:
                    self.assertTrue(client.watching.wait(timeout=5))
                    with client.lock:
                        client.latest = b'\xff\xd8Pi client\xff\xd9'
                    self.assertEqual(viewer.recv(timeout=3), b'\xff\xd8Pi client\xff\xd9')
                    with client.lock:
                        client.latest = b'\xff\xd8Pi next\xff\xd9'
                    self.assertEqual(viewer.recv(timeout=3), b'\xff\xd8Pi next\xff\xd9')
                deadline = time.monotonic() + 3
                while client.watching.is_set() and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertFalse(client.watching.is_set())
            finally:
                client.close()
            self.assertFalse(client.thread.is_alive())
        finally:
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()
        self.assertFalse(thread.is_alive())

    async def check_revocation(self):
        from channels.db import database_sync_to_async
        async with self.socket('/ws/livecam/device/PI01/', self.camera_headers()) as camera:
            await camera.receive_output()
            await camera.receive_output()
            await database_sync_to_async(replace_key)(self.device, revoke=True)
            ROOMS[self.device.pk].camera.checked_at -= 31
            await camera.send_input({'type': 'websocket.receive', 'text': 'heartbeat'})
            self.assertEqual((await camera.receive_output())['code'], 4403)
