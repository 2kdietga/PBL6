import json
import logging
import time
from datetime import timedelta

import paho.mqtt.client as mqtt
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from device_control.protocol import valid_device_code
from vehicles.models import Device
from .models import ACTIVE_STATUSES, DeviceSoftware, DeviceUpdate, SoftwareRelease

logger = logging.getLogger(__name__)


def discard_artifact(release):
    name, storage = release.artifact.name, release.artifact.storage
    release.artifact = ''
    release.save(update_fields=['artifact'])

    def remove():
        try:
            storage.delete(name)
        except OSError:
            logger.exception('Could not remove obsolete OTA artifact %s', name)
    if name:
        transaction.on_commit(remove)


@transaction.atomic
def prune_releases():
    # Keep two most recently approved files. In-flight/installed releases stay pinned.
    releases = list(SoftwareRelease.objects.select_for_update().filter(status='approved').exclude(artifact='').order_by('-reviewed_at', '-created_at'))
    pinned = set(DeviceUpdate.objects.filter(status__in=ACTIVE_STATUSES).values_list('release_id', flat=True))
    installed = set(DeviceSoftware.objects.values_list('running_version', flat=True))
    for release in releases[2:]:
        if release.pk not in pinned and release.version not in installed:
            discard_artifact(release)


@transaction.atomic
def review_release(pk, user, approve, note):
    release = SoftwareRelease.objects.select_for_update().get(pk=pk)
    if release.status != 'pending':
        raise ValidationError('Bản phát hành đã được xử lý. Hãy tải lại trang.')
    if release.uploaded_by_id == user.pk:
        raise ValidationError('Người tải lên không được tự duyệt bản phát hành.')
    if approve and not release.artifact_available:
        raise ValidationError('File ZIP không còn trên server. Cần gửi một bản phát hành mới.')
    release.status = 'approved' if approve else 'rejected'
    release.reviewed_by = user
    release.reviewed_at = timezone.now()
    release.review_note = note[:4000]
    release.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'review_note'])
    if not approve:
        discard_artifact(release)
    # Run after commit to avoid taking all release locks while holding one review lock.
    transaction.on_commit(prune_releases)
    return release


@transaction.atomic
def create_update(release_id, device_id, user):
    device = Device.objects.select_for_update().get(pk=device_id)
    release = SoftwareRelease.objects.select_for_update().get(pk=release_id)
    if release.status != 'approved' or not release.artifact_available:
        raise ValidationError('Chỉ triển khai bản đã duyệt và còn file ZIP.')
    if not valid_device_code(device.device_code):
        raise ValidationError('Mã thiết bị không hợp lệ cho MQTT.')
    if DeviceUpdate.objects.filter(device=device, status__in=ACTIVE_STATUSES).exists():
        raise ValidationError('Thiết bị đã có một yêu cầu cập nhật chưa kết thúc.')
    state = DeviceSoftware.objects.filter(device=device).first()
    return DeviceUpdate.objects.create(device=device, release=release, requested_by=user, previous_version=state.running_version if state else '')


@transaction.atomic
def record_status(device_id, update_id, payload):
    Device.objects.select_for_update().get(pk=device_id)
    update = DeviceUpdate.objects.select_for_update().select_related('release').get(pk=update_id, device_id=device_id)
    status = payload.get('status')
    if not isinstance(status, str) or status not in {'downloading', 'installing', 'succeeded', 'failed', 'rolled_back'}:
        raise ValidationError('Trạng thái OTA không hợp lệ.')
    running = payload.get('running_version', '')
    error = payload.get('error', '')
    if not isinstance(running, str) or len(running) > 64 or not isinstance(error, str) or len(error) > 2000:
        raise ValidationError('running_version hoặc error không hợp lệ.')
    if status == 'succeeded' and (running != update.release.version or payload.get('healthy') is not True):
        raise ValidationError('Chỉ báo thành công khi đúng phiên bản đang chạy và healthy=true.')
    if status == 'rolled_back' and (not running or running == update.release.version or payload.get('healthy') is not True):
        raise ValidationError('Khôi phục cần báo phiên bản cũ đang chạy và healthy=true.')
    if status == 'rolled_back' and update.previous_version and running != update.previous_version:
        raise ValidationError('Phiên bản khôi phục khác phiên bản trước khi cập nhật.')
    if update.status not in ACTIVE_STATUSES:
        if update.status == status and update.running_version == running and update.error == error:
            return update  # Lost HTTP response: retry of the exact terminal result.
        raise ValidationError('Yêu cầu đã kết thúc; không nhận kết quả khác hoặc báo cáo cũ.')
    if update.status == 'installing' and status == 'downloading':
        raise ValidationError('Không được lùi từ đang cài về đang tải.')
    update.status, update.running_version, update.error = status, running, error
    update.save(update_fields=['status', 'running_version', 'error', 'updated_at'])
    if status in ('succeeded', 'rolled_back'):
        DeviceSoftware.objects.update_or_create(device_id=device_id, defaults={'running_version': running})
    if status not in ACTIVE_STATUSES:
        transaction.on_commit(prune_releases)
    return update


def publish_updates(client, pending, *, replay=False):
    """Called by the existing worker. PUBACK records notification, never installation."""
    now = timezone.now()
    for pk, (info, started) in list(pending.items()):
        if info.is_published():
            DeviceUpdate.objects.filter(pk=pk, status__in=ACTIVE_STATUSES).update(last_notified_at=now)
            pending.pop(pk)
        elif time.monotonic() - started > 30:
            pending.pop(pk)
    if replay:
        pending.clear()
    due = Q(last_notified_at__isnull=True) | Q(last_notified_at__lt=now - timedelta(seconds=30))
    updates = DeviceUpdate.objects.filter(status__in=ACTIVE_STATUSES).select_related('device', 'release')
    if not replay:
        updates = updates.filter(due)
    for update in updates.order_by('created_at')[:100]:
        if update.pk in pending or not valid_device_code(update.device.device_code):
            continue
        if update.release.status != 'approved' or not update.release.artifact_available:
            continue  # The HTTP API/UI explicitly reports missing artifacts.
        info = client.publish(f'savelife/{update.device.device_code}/ota/desired', json.dumps({
            'device_id': update.device.device_code,
            'deployment_id': str(update.pk),
            'version': update.release.version,
        }), qos=1, retain=False)
        if info.rc == mqtt.MQTT_ERR_SUCCESS:
            pending[update.pk] = (info, time.monotonic())
