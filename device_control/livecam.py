"""Single-process live JPEG relay. No frames are stored on disk or in the DB."""
import asyncio
import json
import time
from contextlib import suppress
from hashlib import sha256

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.contrib.auth.hashers import check_password

from vehicles.models import Device

MAX_FRAME = 512 * 1024
ROOMS = {}


class Room:
    def __init__(self):
        self.camera = None
        self.viewers = set()
        self.frame = None
        self.version = 0


def cleanup(pk, room):
    if room.camera is None and not room.viewers:
        ROOMS.pop(pk, None)


@database_sync_to_async
def authenticate_camera(code, authorization):
    if not authorization.startswith('Bearer ') or len(authorization) > 512:
        return None
    secret = authorization[7:]
    device = Device.objects.filter(device_code=code).first()
    if not device or not device.api_key_hash:
        return None
    if device.api_key_digest and device.api_key_digest != sha256(secret.encode()).hexdigest():
        return None
    return device.pk if check_password(secret, device.api_key_hash) else None


async def camera_state(room):
    if room.camera:
        with suppress(OSError, RuntimeError, asyncio.TimeoutError):
            await asyncio.wait_for(room.camera.send(text_data=json.dumps(
                {'type': 'state', 'watching': bool(room.viewers)})), timeout=5)


class CameraConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.room = None
        headers = dict(self.scope['headers'])
        self.code = self.scope['url_route']['kwargs']['code']
        self.authorization = headers.get(b'authorization', b'').decode('latin1')
        self.pk = await authenticate_camera(self.code, self.authorization)
        if self.pk is None:
            await self.close(code=4403)
            return
        room = ROOMS.setdefault(self.pk, Room())
        if room.camera is not None:
            await self.close(code=4409)
            return
        self.room = room
        room.camera = self
        self.checked_at = time.monotonic()
        self.last_frame = 0
        await self.accept()
        await camera_state(room)

    async def receive(self, text_data=None, bytes_data=None):
        # Recheck revoked/replaced keys on heartbeat, even while no one watches.
        now = time.monotonic()
        if now - self.checked_at > 30:
            if await authenticate_camera(self.code, self.authorization) != self.pk:
                await self.close(code=4403)
                return
            self.checked_at = now
        if bytes_data is not None:
            if len(bytes_data) > MAX_FRAME or not bytes_data.startswith(b'\xff\xd8') or not bytes_data.endswith(b'\xff\xd9'):
                await self.close(code=4400)
                return
            if self.room.viewers and now - self.last_frame >= 1 / 15:
                self.room.frame = bytes_data
                self.room.version += 1
                self.last_frame = now
            await self.send(text_data='{"type":"ack"}')
        elif text_data is not None:
            await camera_state(self.room)

    async def disconnect(self, code):
        if self.room and self.room.camera is self:
            self.room.camera = None
            self.room.frame = None
            cleanup(self.pk, self.room)


class ViewerConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.room = None
        self.pump = None
        user = self.scope['user']
        self.pk = self.scope['url_route']['kwargs']['pk']
        if not (user.is_authenticated and user.is_active and (user.is_superuser or user.role == 'ADMIN')):
            await self.close(code=4403)
            return
        if not await database_sync_to_async(Device.objects.filter(pk=self.pk).exists)():
            await self.close(code=4404)
            return
        self.room = ROOMS.setdefault(self.pk, Room())
        self.room.viewers.add(self)
        self.ready = True
        self.sent_version = self.room.version
        self.last_ack = time.monotonic()
        await self.accept()
        await camera_state(self.room)
        self.pump = asyncio.create_task(self.frames())

    async def frames(self):
        try:
            while True:
                await asyncio.sleep(1 / 15)
                if time.monotonic() - self.last_ack > 60:
                    await self.close(code=4408)
                    return
                room = self.room
                if self.ready and room.frame is not None and self.sent_version != room.version:
                    self.ready = False
                    self.sent_version = room.version
                    await asyncio.wait_for(self.send(bytes_data=room.frame), timeout=5)
        except (asyncio.TimeoutError, OSError):
            await self.close(code=4408)

    async def receive(self, text_data=None, bytes_data=None):
        if text_data == 'ack':
            self.ready = True
            self.last_ack = time.monotonic()
        elif text_data == 'heartbeat':
            self.last_ack = time.monotonic()
            await self.send(text_data=json.dumps({'type': 'status', 'online': self.room.camera is not None}))

    async def disconnect(self, code):
        if self.pump:
            self.pump.cancel()
            with suppress(asyncio.CancelledError):
                await self.pump
        if self.room:
            self.room.viewers.discard(self)
            if not self.room.viewers:
                self.room.frame = None
            await camera_state(self.room)
            cleanup(self.pk, self.room)
