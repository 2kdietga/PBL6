"""Direct authenticated Cloudinary video uploads; server verifies stored assets."""
import json
import math
import time
from datetime import timedelta
from uuid import uuid4

import cloudinary.api
import cloudinary.utils
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from accounts.media_services import cloud_config, MediaError
from driving.device_api import device_endpoint, reply
from driving.device_protocol import DeviceAPIError
from driving.session_services import locked_device
from .models import Evidence, Violation, VideoUpload


def payload(request):
    if request.content_type != 'application/json':
        raise DeviceAPIError('INVALID_PAYLOAD', 'Cần application/json.')
    try:
        length = int(request.META.get('CONTENT_LENGTH') or 0)
        if not 0 < length <= 4096:
            raise ValueError()
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (ValueError, UnicodeError):
        raise DeviceAPIError('INVALID_PAYLOAD', 'JSON không hợp lệ hoặc vượt 4 KiB.')


def owned_event(request, event_id):
    event = Violation.objects.filter(source_device=request.device, event_id=event_id).first()
    if event is None:
        raise DeviceAPIError('EVENT_NOT_FOUND', 'Gửi sự kiện và ảnh trước khi gửi video.', 404)
    return event


def storage_config():
    try:
        return cloud_config()
    except MediaError as exc:
        raise DeviceAPIError('STORAGE_UNAVAILABLE', 'Chưa cấu hình lưu video.', 503, 'RETRY_LATER', 10) from exc


@device_endpoint('POST', require_ready=False)
def initiate(request, event_id):
    event = owned_event(request, event_id)
    data = payload(request)
    try:
        if set(data) != {'started_at', 'ended_at'}:
            raise ValueError()
        start, end = (parse_datetime(data[key]) for key in ('started_at', 'ended_at'))
        if not start or not end or timezone.is_naive(start) or timezone.is_naive(end):
            raise ValueError()
        if not 0 < (end - start).total_seconds() <= settings.VIDEO_MAX_SECONDS:
            raise ValueError()
        if not start <= event.detected_at <= end or end > timezone.now() + timedelta(minutes=3):
            raise ValueError()
    except (ValueError, TypeError):
        raise DeviceAPIError('INVALID_CLIP_TIME', 'Clip phải chứa thời điểm vi phạm, dài tối đa 30 giây, có múi giờ.')
    config = storage_config()
    with transaction.atomic():
        locked_device(request.device, require_ready=False)
        Violation.objects.select_for_update().get(pk=event.pk)
        upload, _ = VideoUpload.objects.get_or_create(violation=event, defaults={
            'public_id': f'savelife/violation-videos/{request.device.pk}/{uuid4().hex}',
            'started_at': start, 'ended_at': end})
        if upload.started_at != start or upload.ended_at != end:
            raise DeviceAPIError('CLIP_CONFLICT', 'Giữ nguyên clip và metadata khi thử lại.', 409)
        if upload.state == 'ready':
            return reply(request, 'VIDEO_READY', 'Video đã lưu.', data={'evidence_id': upload.evidence_id})
        if upload.state == 'failed':
            raise DeviceAPIError('VIDEO_REJECTED', 'Asset không hợp lệ; cần quản trị viên xử lý.', 422)
    params = {'timestamp': int(time.time()), 'public_id': upload.public_id,
              'type': 'authenticated', 'overwrite': 'false', 'allowed_formats': 'mp4'}
    signature = cloudinary.utils.api_sign_request(params, config['api_secret'])
    return reply(request, 'VIDEO_UPLOAD_GRANTED', 'Tải video lên Cloudinary rồi gọi complete.', data={
        'upload_url': f"https://api.cloudinary.com/v1_1/{config['cloud_name']}/video/upload",
        'fields': {**params, 'api_key': config['api_key'], 'signature': signature},
        'max_bytes': settings.VIDEO_MAX_BYTES, 'max_duration_seconds': settings.VIDEO_MAX_SECONDS})


@device_endpoint('POST', require_ready=False)
def complete(request, event_id):
    event = owned_event(request, event_id)
    if request.META.get('CONTENT_LENGTH', '') not in ('', '0'):
        raise DeviceAPIError('INVALID_PAYLOAD', 'Complete không nhận body; server tự kiểm tra asset.')
    upload = VideoUpload.objects.filter(violation=event).first()
    if upload is None:
        raise DeviceAPIError('UPLOAD_NOT_FOUND', 'Gọi video/initiate trước.', 404)
    if upload.state == 'ready':
        return reply(request, 'VIDEO_READY', 'Video đã lưu.', data={'evidence_id': upload.evidence_id})
    config = storage_config()
    try:
        asset = cloudinary.api.resource(upload.public_id, resource_type='video', type='authenticated',
                                        media_metadata=True, timeout=20, **config)
    except cloudinary.api.NotFound:
        raise DeviceAPIError('VIDEO_NOT_UPLOADED', 'Chưa tìm thấy video. Kiểm tra upload rồi thử lại.', 409, 'RETRY_LATER', 10)
    except Exception as exc:
        raise DeviceAPIError('STORAGE_UNAVAILABLE', 'Chưa kiểm tra được video.', 503, 'RETRY_LATER', 10) from exc
    try:
        duration, size = float(asset['duration']), int(asset['bytes'])
        expected = (upload.ended_at - upload.started_at).total_seconds()
        valid = (asset['public_id'] == upload.public_id and asset['resource_type'] == 'video'
                 and asset['type'] == 'authenticated' and asset['format'] == 'mp4'
                 and math.isfinite(duration) and 0 < duration <= settings.VIDEO_MAX_SECONDS
                 and abs(duration - expected) <= 2 and 0 < size <= settings.VIDEO_MAX_BYTES
                 and asset.get('video', {}).get('codec') == 'h264'
                 and asset['secure_url'].startswith('https://'))
    except (KeyError, ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        VideoUpload.objects.filter(pk=upload.pk).exclude(state='ready').update(state='failed')
        raise DeviceAPIError('VIDEO_REJECTED', 'Cần MP4/H.264, tối đa 20 MiB/30 giây và đúng thời lượng.', 422)
    with transaction.atomic():
        locked_device(request.device, require_ready=False)
        upload = VideoUpload.objects.select_for_update().get(pk=upload.pk)
        if upload.state != 'ready':
            evidence = Evidence.objects.create(violation=event, type='VIDEO', authenticated=True,
                url=asset['secure_url'], cloudinary_public_id=upload.public_id, captured_at=upload.started_at)
            upload.evidence = evidence
            upload.state, upload.duration, upload.size_bytes = 'ready', duration, size
            upload.save()
    return reply(request, 'VIDEO_READY', 'Video đã lưu.', data={'evidence_id': upload.evidence_id})


@login_required
@require_GET
@never_cache
def play(request, pk):
    from .views import visible_violations
    evidence = get_object_or_404(Evidence, pk=pk, authenticated=True,
        violation__in=visible_violations(request.user))
    try:
        # Signed, short-lived download URL supports the original MP4 asset.
        url = cloudinary.utils.private_download_url(evidence.cloudinary_public_id, 'mp4',
            resource_type='video', type='authenticated', expires_at=int(time.time()) + 300,
            attachment=False, **cloud_config())
    except MediaError:
        from django.http import HttpResponse
        return HttpResponse('Chưa cấu hình lưu video.', status=503)
    response = HttpResponseRedirect(url)
    response['Referrer-Policy'] = 'no-referrer'
    return response
