"""Verify videos already uploaded by Pi and authorize private playback."""
import math
import time
from datetime import timedelta
from urllib.parse import urlsplit

import cloudinary.api
import cloudinary.utils
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from accounts.media_services import cloud_config, MediaError
from driving.device_protocol import DeviceAPIError
from .models import Evidence


def parse_video(data, device, event_id, detected_at):
    required = {'public_id', 'started_at', 'ended_at'}
    if not isinstance(data, dict) or not required <= set(data) or set(data) - required - {'delivery_type'}:
        raise DeviceAPIError('INVALID_PAYLOAD', 'video cần public_id, started_at, ended_at; delivery_type là tùy chọn.')
    # Pi chooses the ID locally before upload. No server grant is involved.
    expected_id = f'savelife/violation-videos/{device.device_code}/{event_id}'
    if data['public_id'] != expected_id:
        raise DeviceAPIError('INVALID_VIDEO_ID', f'public_id phải là {expected_id}.')
    delivery = data.get('delivery_type', 'upload')
    if delivery not in ('upload', 'authenticated'):
        raise DeviceAPIError('INVALID_PAYLOAD', 'delivery_type phải là upload hoặc authenticated.')
    try:
        start, end = (parse_datetime(data[key]) if isinstance(data[key], str) else None
                      for key in ('started_at', 'ended_at'))
        if not start or not end or timezone.is_naive(start) or timezone.is_naive(end):
            raise ValueError()
        if not 0 < (end - start).total_seconds() <= settings.VIDEO_MAX_SECONDS:
            raise ValueError()
        if not start <= detected_at <= end or end > timezone.now() + timedelta(minutes=3):
            raise ValueError()
    except (ValueError, TypeError, OverflowError):
        raise DeviceAPIError('INVALID_CLIP_TIME', 'Clip phải chứa thời điểm vi phạm, dài tối đa 30 giây, có múi giờ.')
    return {'public_id': expected_id, 'started_at': start, 'ended_at': end, 'delivery_type': delivery}


def verify_video(video):
    try:
        config = cloud_config()
    except MediaError as exc:
        raise DeviceAPIError('STORAGE_UNAVAILABLE', 'Chưa cấu hình kiểm tra video.', 503, 'RETRY_LATER', 10) from exc
    try:
        asset = cloudinary.api.resource(video['public_id'], resource_type='video',
            type=video['delivery_type'], media_metadata=True, timeout=20, **config)
    except cloudinary.api.NotFound as exc:
        raise DeviceAPIError('VIDEO_NOT_UPLOADED', 'Chưa tìm thấy video trên Cloudinary. Upload xong rồi gửi lại sự kiện.',
                             409, 'RETRY_LATER', 10) from exc
    except Exception as exc:
        raise DeviceAPIError('STORAGE_UNAVAILABLE', 'Chưa kiểm tra được video.', 503, 'RETRY_LATER', 10) from exc
    try:
        duration, size = float(asset['duration']), int(asset['bytes'])
        expected = (video['ended_at'] - video['started_at']).total_seconds()
        url = urlsplit(asset['secure_url'])
        valid = (asset['public_id'] == video['public_id'] and asset['resource_type'] == 'video'
                 and asset['type'] == video['delivery_type'] and asset['format'] == 'mp4'
                 and math.isfinite(duration) and 0 < duration <= settings.VIDEO_MAX_SECONDS
                 and abs(duration - expected) <= 2 and 0 < size <= settings.VIDEO_MAX_BYTES
                 and asset.get('video', {}).get('codec') == 'h264'
                 and url.scheme == 'https' and bool(url.hostname) and not url.username and not url.password)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        valid = False
    if not valid:
        raise DeviceAPIError('VIDEO_REJECTED', 'Cần MP4/H.264, tối đa 20 MiB/30 giây và đúng thời lượng.', 422)
    return {'url': asset['secure_url'], 'duration': duration, 'size_bytes': size}


@login_required
@require_GET
@never_cache
def play(request, pk):
    from .views import visible_violations
    evidence = get_object_or_404(Evidence, pk=pk, type='VIDEO', authenticated=True,
        violation__in=visible_violations(request.user))
    try:
        url = cloudinary.utils.private_download_url(evidence.cloudinary_public_id, 'mp4',
            resource_type='video', type='authenticated', expires_at=int(time.time()) + 300,
            attachment=False, **cloud_config())
    except MediaError:
        return HttpResponse('Chưa cấu hình lưu video.', status=503)
    response = HttpResponseRedirect(url)
    response['Referrer-Policy'] = 'no-referrer'
    return response
