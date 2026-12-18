import json

from django.core.exceptions import ValidationError
from django.http import Http404
from django.urls import reverse

from driving.device_api import device_endpoint, reply
from driving.device_protocol import DeviceAPIError
from .models import ACTIVE_STATUSES, DeviceUpdate
from .services import record_status
from .views import artifact_response


def device_update(request, pk):
    try:
        return DeviceUpdate.objects.select_related('release').get(pk=pk, device=request.device)
    except DeviceUpdate.DoesNotExist:
        raise DeviceAPIError('OTA_NOT_FOUND', 'Không tìm thấy yêu cầu cập nhật.', 404)


def require_artifact(update):
    if update.release.status != 'approved' or not update.release.artifact_available:
        raise DeviceAPIError('OTA_FILE_MISSING', 'File ZIP không còn trên server. Liên hệ admin.', 409, 'CONTACT_ADMIN')


@device_endpoint('GET', require_ready=False)
def pending(request):
    update = DeviceUpdate.objects.filter(device=request.device, status__in=ACTIVE_STATUSES).select_related('release').first()
    if update is None:
        return reply(request, 'OTA_NONE', 'Không có yêu cầu cập nhật.', data=None)
    if update.release.status != 'approved' or not update.release.artifact_available:
        return reply(request, 'OTA_FILE_MISSING', 'File ZIP không còn trên server. Liên hệ admin.',
                     status=409, action='CONTACT_ADMIN', data={
                         'deployment_id': str(update.pk),
                         'status_path': reverse('ota-device-status', args=[update.pk]),
                     })
    return reply(request, 'OTA_PENDING', 'Có yêu cầu cập nhật.', data={
        'deployment_id': str(update.pk), 'version': update.release.version,
        'sha256': update.release.sha256, 'size_bytes': update.release.size_bytes,
        'status': update.status,
        'download_path': reverse('ota-device-download', args=[update.pk]),
        'status_path': reverse('ota-device-status', args=[update.pk]),
    })


@device_endpoint('GET', require_ready=False)
def download(request, pk):
    update = device_update(request, pk)
    if update.status not in ACTIVE_STATUSES:
        raise DeviceAPIError('OTA_FINISHED', 'Yêu cầu đã kết thúc.', 409)
    require_artifact(update)
    try:
        return artifact_response(update.release)
    except Http404:
        raise DeviceAPIError('OTA_FILE_MISSING', 'File ZIP không còn trên server.', 409)


@device_endpoint('POST', require_ready=False)
def status(request, pk):
    device_update(request, pk)
    if request.content_type != 'application/json':
        raise DeviceAPIError('INVALID_JSON', 'Gửi Content-Type application/json.', 415)
    try:
        length = int(request.META.get('CONTENT_LENGTH') or 0)
        if length > 8192 or len(request.body) > 8192:
            raise DeviceAPIError('OTA_REPORT_TOO_LARGE', 'Báo cáo tối đa 8 KiB.', 413)
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, UnicodeDecodeError):
        raise DeviceAPIError('INVALID_JSON', 'JSON không hợp lệ.')
    try:
        update = record_status(request.device.pk, pk, payload)
    except ValidationError as exc:
        raise DeviceAPIError('OTA_REPORT_REJECTED', ' '.join(exc.messages), 409)
    return reply(request, 'OTA_REPORTED', 'Đã nhận kết quả.', data={'deployment_id': str(update.pk), 'status': update.status})
