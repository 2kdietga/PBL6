import uuid

from django.conf import settings
from django.db import models

from .storage import PrivateOTAStorage, release_path


ACTIVE_STATUSES = ('pending', 'downloading', 'installing')


class SoftwareRelease(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Chờ duyệt'
        APPROVED = 'approved', 'Đã duyệt'
        REJECTED = 'rejected', 'Từ chối'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.CharField(max_length=64, unique=True)
    notes = models.TextField(blank=True)
    artifact = models.FileField(storage=PrivateOTAStorage(), upload_to=release_path, blank=True)
    sha256 = models.CharField(max_length=64, editable=False)
    size_bytes = models.PositiveIntegerField(editable=False)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='ota_uploads')
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='ota_reviews', null=True, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    @property
    def artifact_available(self):
        return bool(self.artifact and self.artifact.storage.exists(self.artifact.name))

    def __str__(self):
        return self.version


class DeviceSoftware(models.Model):
    device = models.OneToOneField('vehicles.Device', on_delete=models.CASCADE, related_name='software')
    running_version = models.CharField(max_length=64, blank=True)
    reported_at = models.DateTimeField(auto_now=True)


class DeviceUpdate(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Chờ thiết bị'
        DOWNLOADING = 'downloading', 'Đang tải'
        INSTALLING = 'installing', 'Đang cài'
        SUCCEEDED = 'succeeded', 'Thành công'
        FAILED = 'failed', 'Lỗi'
        ROLLED_BACK = 'rolled_back', 'Đã khôi phục bản cũ'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    device = models.ForeignKey('vehicles.Device', on_delete=models.PROTECT, related_name='ota_updates')
    release = models.ForeignKey(SoftwareRelease, on_delete=models.PROTECT, related_name='deployments')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    previous_version = models.CharField(max_length=64, blank=True)
    running_version = models.CharField(max_length=64, blank=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['device'], condition=models.Q(status__in=ACTIVE_STATUSES), name='one_active_ota_per_device')]
