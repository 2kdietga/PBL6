"""Expiring viewers, MQTT demand and path-scoped MediaMTX credentials."""
import json
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from driving.device_api import device_endpoint, reply
from driving.device_protocol import DeviceAPIError
from frontend.views import admin_required
from vehicles.models import Device
from .models import LiveStream, LiveViewer
from .protocol import valid_device_code

SALT = 'savelife.media.v1'


def configured():
    return (urlsplit(settings.MEDIA_WEBRTC_URL).scheme == 'https'
            and urlsplit(settings.MEDIA_PUBLISH_URL).scheme == 'rtsps')


def token(device, action, **extra):
    return signing.dumps({'device': device.pk, 'path': f'devices/{device.device_code}',
                          'action': action, **extra}, salt=SALT)


@admin_required
@require_POST
@never_cache
def viewer(request, pk):
    device = get_object_or_404(Device.objects.select_related('vehicle'), pk=pk)
    if not configured():
        return JsonResponse({'error': 'Chưa cấu hình máy chủ video.'}, status=503)
    if not valid_device_code(device.device_code) or device.status == 'MAINTENANCE' or device.vehicle.status != 'ACTIVE':
        return JsonResponse({'error': 'Thiết bị chưa sẵn sàng.'}, status=409)
    with transaction.atomic():
        Device.objects.select_for_update().get(pk=pk)
        now = timezone.now()
        had_viewers = LiveViewer.objects.filter(device=device, expires_at__gt=now).exists()
        # Renewal cannot revive an expired viewer. Each browser tab owns a UUID.
        raw_id = request.POST.get('viewer_id')
        if raw_id:
            try:
                viewer_id = uuid.UUID(raw_id)
            except ValueError:
                return JsonResponse({'error': 'Phiên xem không hợp lệ.'}, status=400)
            row = get_object_or_404(LiveViewer, pk=viewer_id, user=request.user, device=device)
            if request.POST.get('action') == 'stop':
                row.delete()
                return JsonResponse({'stopped': True})
            if row.expires_at <= now:
                return JsonResponse({'error': 'Phiên xem hết hạn. Bấm xem lại.'}, status=410)
            row.expires_at = now + timedelta(seconds=settings.LIVE_LEASE_SECONDS)
            row.save()
        else:
            row = LiveViewer.objects.create(device=device, user=request.user,
                expires_at=now + timedelta(seconds=settings.LIVE_LEASE_SECONDS))
        stream, created = LiveStream.objects.get_or_create(device=device, defaults={'expires_at': row.expires_at})
        if not created:
            if stream.expires_at <= now or not had_viewers:
                stream.request_id = uuid.uuid4()
                stream.state, stream.error = 'starting', ''
            stream.expires_at = row.expires_at
            stream.save()
    return JsonResponse({'viewer_id': str(row.pk), 'state': stream.state,
        'error': stream.error, 'reported_at': stream.reported_at,
        'whep_url': f'{settings.MEDIA_WEBRTC_URL}/devices/{device.device_code}/whep',
        'token': token(device, 'read', viewer=str(row.pk)), 'renew_after_seconds': 20})


@device_endpoint('GET')
def grant(request):
    stream = LiveStream.objects.filter(device=request.device, expires_at__gt=timezone.now()).first()
    if not configured() or not stream or not LiveViewer.objects.filter(device=request.device, expires_at__gt=timezone.now()).exists():
        raise DeviceAPIError('LIVE_NOT_REQUESTED', 'Không có phiên xem.', 409)
    return reply(request, 'LIVE_GRANTED', 'Quyền phát video tạm thời.', data={
        'request_id': str(stream.request_id), 'expires_at': stream.expires_at.isoformat(),
        'publish_url': f'{settings.MEDIA_PUBLISH_URL}/devices/{request.device.device_code}',
        'username': 'device', 'password': token(request.device, 'publish', request_id=str(stream.request_id), key=request.device.api_key_digest)})


@csrf_exempt
@require_POST
@never_cache
def media_auth(request):
    """MediaMTX HTTP auth. Signed credentials authorize exactly one path/action."""
    try:
        if int(request.META.get('CONTENT_LENGTH') or 0) > 8192:
            raise ValueError()
        body = json.loads(request.body)
        credential = body.get('token') or body.get('password')
        claims = signing.loads(credential, salt=SALT, max_age=300)
        if body.get('action') != claims['action'] or body.get('path') != claims['path']:
            raise ValueError()
        device = Device.objects.select_related('vehicle').get(pk=claims['device'])
        if claims['path'] != f'devices/{device.device_code}' or device.status == 'MAINTENANCE' or device.vehicle.status != 'ACTIVE':
            raise ValueError()
        now = timezone.now()
        if claims['action'] == 'read':
            row = LiveViewer.objects.select_related('user').get(pk=claims['viewer'], device=device, expires_at__gt=now)
            if not row.user.is_active or not (row.user.is_superuser or row.user.role == 'ADMIN'):
                raise ValueError()
        elif claims['action'] == 'publish':
            if not device.api_key_digest or claims.get('key') != device.api_key_digest:
                raise ValueError()
            row = LiveStream.objects.get(device=device, request_id=claims['request_id'], expires_at__gt=now)
            if not LiveViewer.objects.filter(device=device, expires_at__gt=now).exists():
                raise ValueError()
        else:
            raise ValueError()
        # Pi enforces the shorter demand lease independently. Established media
        # sessions re-authorize every five minutes (revocation upper bound).
        return JsonResponse({'expireAt': (now + timedelta(seconds=300)).isoformat()})
    except (ValueError, TypeError, KeyError, AttributeError, ValidationError, signing.BadSignature,
            Device.DoesNotExist, LiveViewer.DoesNotExist, LiveStream.DoesNotExist):
        return JsonResponse({'error': 'Unauthorized'}, status=401)


def publish_demand(client, now):
    """Repeated non-retained commands; Pi expires locally if worker disappears."""
    LiveViewer.objects.filter(expires_at__lte=now).delete()
    for stream in LiveStream.objects.select_related('device__vehicle').all():
        if stream.last_sent_at and (now - stream.last_sent_at).total_seconds() < 10:
            continue
        expires = LiveViewer.objects.filter(device=stream.device, expires_at__gt=now).order_by('-expires_at').values_list('expires_at', flat=True).first()
        enabled = bool(expires and stream.device.status != 'MAINTENANCE' and stream.device.vehicle.status == 'ACTIVE')
        if not valid_device_code(stream.device.device_code):
            continue
        if not enabled and stream.state == 'stopped':
            continue
        payload = {'device_id': stream.device.device_code, 'request_id': str(stream.request_id),
                   'action': 'start' if enabled else 'stop',
                   'expires_at': (expires or now).isoformat()}
        info = client.publish(f'savelife/{stream.device.device_code}/live/command', json.dumps(payload), qos=1, retain=False)
        if info.rc == 0:
            LiveStream.objects.filter(pk=stream.pk, request_id=stream.request_id).update(last_sent_at=now)


def report(device, payload, retained):
    if retained or payload.get('state') not in ('starting', 'streaming', 'stopped', 'error'):
        return False
    try:
        request_id = uuid.UUID(payload.get('request_id', ''))
    except (ValueError, TypeError, AttributeError):
        return False
    return bool(LiveStream.objects.filter(device=device, request_id=request_id).update(
        state=payload['state'], error=str(payload.get('error', ''))[:256], reported_at=timezone.now()))
