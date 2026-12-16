"""Verify videos already uploaded by Pi and authorize private playback."""
import math
import logging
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

logger = logging.getLogger(__name__)


def video_codec(asset):
    """Admin media_metadata responses differ from upload responses."""
    metadata = asset.get('video_metadata') or {}
    if not isinstance(metadata, dict):
        metadata = {}
    for video in (asset.get('video'), metadata.get('video')):
        if isinstance(video, dict) and video.get('codec'):
            return video['codec']
    return metadata.get('codec') or asset.get('codec')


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


def verify_video(video, *, request_id=None):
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
    if not isinstance(asset, dict):
        raise DeviceAPIError('VIDEO_REJECTED', 'Metadata Cloudinary không hợp lệ.', 422)
    reasons = []
    expected = (video['ended_at'] - video['started_at']).total_seconds()
    codec = video_codec(asset)
    try:
        duration, size = float(asset['duration']), int(asset['bytes'])
        url = urlsplit(asset['secure_url'])
        if asset['public_id'] != video['public_id']:
            reasons.append('public_id không khớp')
        if asset['resource_type'] != 'video' or asset.get('has_video') is False:
            reasons.append('asset không có video')
        if asset['type'] != video['delivery_type']:
            reasons.append('delivery_type không khớp')
        if asset['format'] != 'mp4':
            reasons.append('định dạng phải là MP4')
        if codec != 'h264':
            reasons.append('codec phải là H.264')
        if not math.isfinite(duration) or not 0 < duration <= settings.VIDEO_MAX_SECONDS:
            reasons.append(f'thời lượng phải lớn hơn 0 và tối đa {settings.VIDEO_MAX_SECONDS} giây')
        elif abs(duration - expected) > 2:
            reasons.append(f'thời lượng thực {duration:.3f}s lệch metadata {expected:.3f}s quá 2 giây')
        if not 0 < size <= settings.VIDEO_MAX_BYTES:
            reasons.append('dung lượng phải lớn hơn 0 và tối đa 20 MiB')
        if url.scheme != 'https' or not url.hostname or url.username or url.password:
            reasons.append('URL video phải là HTTPS hợp lệ')
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        reasons.append('metadata Cloudinary thiếu hoặc không hợp lệ')
    if reasons:
        logger.warning('Video rejected: request_id=%s public_id=%r reasons=%r codec=%r duration=%r expected_duration=%s bytes=%r',
            request_id, video['public_id'], reasons, codec, asset.get('duration'), expected, asset.get('bytes'))
        raise DeviceAPIError('VIDEO_REJECTED', 'Video không hợp lệ: ' + '; '.join(reasons) + '.', 422)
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
