from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone
import uuid


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        USER = "USER", "User"
        TECHNICIAN = "TECHNICIAN", "Nhân viên kỹ thuật"

    role = models.CharField(
        max_length=16,
        choices=Role.choices,
        default=Role.USER,
    )

    def __str__(self):
        return self.username

class DriverProfile(models.Model):
    class ApprovalStatus(models.TextChoices):
        INCOMPLETE = "INCOMPLETE", "Incomplete"
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="driver_profile",
    )

    full_name = models.CharField(max_length=255)
    date_of_birth = models.DateField()

    phone = models.CharField(max_length=20)
    address = models.TextField()

    approval_status = models.CharField(
        max_length=10,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.INCOMPLETE,
    )

    # Kept after resubmission so the reviewer can compare; cleared on approval.
    rejection_reason = models.TextField(blank=True, default='', db_default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.full_name

    @property
    def missing_requirements(self):
        missing = []
        if not all((self.full_name.strip(), self.date_of_birth, self.phone.strip(), self.address.strip())):
            missing.append('thông tin cá nhân')
        license = DriverLicense.objects.filter(driver_id=self.pk).first() if self.pk else None
        face = FaceProfile.objects.filter(driver_id=self.pk).first() if self.pk else None
        if not license or not all((license.license_number, license.license_class, license.front_image_url, license.back_image_url)):
            missing.append('GPLX và ảnh hai mặt')
        if not face or not face.face_image_url or not face.embedding:
            missing.append('ảnh và dữ liệu khuôn mặt')
        return missing

    @property
    def can_approve(self):
        if self.missing_requirements:
            return False
        license = DriverLicense.objects.get(driver_id=self.pk)
        face = FaceProfile.objects.get(driver_id=self.pk)
        return license.is_valid and license.issued_date <= timezone.localdate() and face.approval_status == 'APPROVED'

    def save(self, *args, **kwargs):
        if self.missing_requirements:
            pending = self.pk and (
                DriverLicense.objects.filter(driver_id=self.pk, status='PENDING').exists()
                or FaceProfile.objects.filter(driver_id=self.pk, approval_status='PENDING').exists()
            )
            self.approval_status = self.ApprovalStatus.PENDING if pending else self.ApprovalStatus.INCOMPLETE
        elif self.approval_status == 'INCOMPLETE' or (self.approval_status == 'APPROVED' and not self.can_approve):
            self.approval_status = self.ApprovalStatus.PENDING
        if kwargs.get('update_fields') is not None:
            kwargs['update_fields'] = set(kwargs['update_fields']) | {'approval_status', 'updated_at'}
        super().save(*args, **kwargs)
    
class DriverLicense(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        ACTIVE = "ACTIVE", "Active"
        EXPIRED = "EXPIRED", "Expired"
        REJECTED = "REJECTED", "Rejected"

    driver = models.OneToOneField(
        DriverProfile,
        on_delete=models.PROTECT,
        related_name="driver_license",
    )

    license_number = models.CharField(max_length=50, unique=True)
    license_class = models.CharField(max_length=20)
    license_standard = models.CharField(max_length=10, blank=True, default='',
                                       choices=[('VN_2025', 'Hệ hạng từ 2025')])

    issued_date = models.DateField()
    expiry_date = models.DateField()

    front_image_url = models.URLField()
    front_image_public_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )
    back_image_url = models.URLField()
    back_image_public_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.PENDING,
    )

    # Kept after resubmission so the reviewer can compare; cleared on approval.
    rejection_reason = models.TextField(blank=True, default='', db_default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.license_number} - {self.license_class}"

    @property
    def is_expired(self):
        return self.expiry_date <= timezone.localdate()

    @property
    def is_valid(self):
        return self.status == self.Status.ACTIVE and not self.is_expired

    @property
    def effective_status(self):
        if self.status == self.Status.ACTIVE and self.is_expired:
            return self.Status.EXPIRED
        return self.status

    def get_effective_status_display(self):
        if self.effective_status == self.Status.ACTIVE:
            return 'Còn hiệu lực'
        return self.Status(self.effective_status).label

class FaceProfile(models.Model):
    class ApprovalStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    driver = models.OneToOneField(
        DriverProfile,
        on_delete=models.PROTECT,
        related_name="face_profile",
    )

    face_image_url = models.URLField()
    cloudinary_public_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
    )
    embedding = models.JSONField()
    extra_images = models.JSONField(default=list, blank=True, editable=False)

    approval_status = models.CharField(
        max_length=10,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING,
    )

    # Kept after resubmission so the reviewer can compare; cleared on approval.
    rejection_reason = models.TextField(blank=True, default='', db_default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"FaceProfile - {self.driver.full_name}"


class FaceProcessingJob(models.Model):
    class Status(models.TextChoices):
        QUEUED = 'QUEUED', 'Đang chờ xử lý ảnh'
        RUNNING = 'RUNNING', 'Đang xử lý ảnh khuôn mặt'
        DONE = 'DONE', 'Ảnh đã xử lý xong'
        FAILED = 'FAILED', 'Xử lý ảnh chưa thành công'

    driver = models.OneToOneField(DriverProfile, on_delete=models.CASCADE, related_name='face_job')
    token = models.UUIDField(default=uuid.uuid4)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED, db_index=True)
    replace_avatar = models.BooleanField(default=False)
    replace_extras = models.BooleanField(default=False)
    attempts = models.PositiveSmallIntegerField(default=0)
    available_at = models.DateTimeField(default=timezone.now)
    lease_until = models.DateTimeField(null=True, blank=True)
    error = models.TextField(blank=True)
    uploaded_ids = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class FaceProcessingImage(models.Model):
    job = models.ForeignKey(FaceProcessingJob, on_delete=models.CASCADE, related_name='images')
    is_avatar = models.BooleanField(default=False)
    name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    data = models.BinaryField()
