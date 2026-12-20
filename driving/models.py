import uuid

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.functions import Coalesce

from vehicles.models import DriverVehicleAssignment


class DrivingSession(models.Model):
    trip = models.ForeignKey('DrivingTrip', null=True, blank=True, on_delete=models.PROTECT,
                             related_name='sessions', editable=False)
    end_reason = models.CharField(max_length=24, blank=True, editable=False)
    shift = models.ForeignKey('DrivingShift', null=True, blank=True, on_delete=models.PROTECT,
                              related_name='sessions', editable=False)
    # Historical rows remain unowned; do not guess their device from today's vehicle.
    source_device = models.ForeignKey('vehicles.Device', null=True, blank=True,
                                     on_delete=models.PROTECT, related_name='driving_sessions', editable=False)
    class Status(models.TextChoices):
        STARTED = "STARTED", "Started"
        ENDED = "ENDED", "Ended"

    assignment = models.ForeignKey(
        DriverVehicleAssignment,
        on_delete=models.PROTECT,
        related_name="driving_sessions",
    )
    # Stored to enforce one active session per vehicle across different assignments.
    vehicle = models.ForeignKey('vehicles.Vehicle', on_delete=models.PROTECT,
                                related_name='driving_sessions', editable=False)

    started_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(
        max_length=10,
        choices=Status.choices,
        default=Status.STARTED,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['assignment', '-started_at'], name='session_assignment_start_idx')]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(status='STARTED', ended_at__isnull=True)
                           | models.Q(status='ENDED', ended_at__isnull=False, ended_at__gte=models.F('started_at'))),
                name='session_consistent_times_status'),
            models.UniqueConstraint(fields=['vehicle'], condition=models.Q(status='STARTED'),
                                    name='one_started_session_per_vehicle'),
        ]

    def clean(self):
        super().clean()
        if not self.pk and self.shift_id and self.shift.closed_at:
            raise ValidationError('Ca đã được admin kết thúc; không thể mở thêm phiên.')
        if self.shift_id and self.assignment_id not in (self.shift.assignment_id, self.shift.second_assignment_id):
            raise ValidationError('Ca lái phải thuộc cùng phân công với phiên lái.')
        if self.assignment_id and self.vehicle_id != self.assignment.vehicle_id:
            raise ValidationError('Xe của phiên lái phải khớp với phân công.')
        if not self.pk and self.source_device_id and self.source_device.vehicle_id != self.vehicle_id:
            raise ValidationError('Thiết bị phải thuộc xe của phiên lái.')
        if self.trip_id and (self.shift_id != self.trip.shift_id or self.vehicle_id != self.trip.vehicle_id
                             or self.source_device_id != self.trip.source_device_id):
            raise ValidationError('Phiên phải thuộc đúng chuyến, ca, xe và thiết bị nguồn.')
        if not self.pk and self.trip_id and self.trip.status != 'ACTIVE':
            raise ValidationError('Không mở phiên trong chuyến đã hoàn tất.')

    def save(self, *args, **kwargs):
        with transaction.atomic():
            assignment = DriverVehicleAssignment.objects.select_for_update().get(pk=self.assignment_id)
            self.vehicle_id = assignment.vehicle_id
            if self.pk:
                old = type(self).objects.select_for_update().get(pk=self.pk)
                if old.assignment_id != self.assignment_id or old.vehicle_id != self.vehicle_id:
                    raise ValidationError('Không được đổi phân công hoặc xe của phiên lái đã tạo.')
                if old.source_device_id != self.source_device_id:
                    raise ValidationError('Không được đổi thiết bị nguồn của phiên lái.')
                if old.shift_id != self.shift_id:
                    raise ValidationError('Không được đổi ca của phiên lái đã tạo.')
                if old.trip_id != self.trip_id:
                    raise ValidationError('Không được đổi chuyến của phiên lái đã tạo.')
                if old.status == self.Status.ENDED and any(
                    getattr(old, field) != getattr(self, field)
                    for field in ('started_at', 'ended_at', 'status', 'end_reason')
                ):
                    raise ValidationError('Không được thay đổi phiên lái đã kết thúc.')
            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.assignment.driver.full_name} - "
            f"{self.assignment.vehicle.license_plate}"
        )


class DrivingShiftQuerySet(models.QuerySet):
    def ending_after(self, moment):
        # Completed shifts release the driver/vehicle at the real finish time;
        # planned shifts still reserve their estimated time window.
        return self.filter(cancelled=False).alias(
            effective_end_at=Coalesce('closed_at', 'trip__completed_at', 'end_at')
        ).filter(effective_end_at__gt=moment)

    def overlapping(self, start, end):
        return self.ending_after(start).filter(start_at__lt=end)


class DrivingShift(models.Model):
    objects = DrivingShiftQuerySet.as_manager()
    replaces = models.OneToOneField('self', null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name='replacement', editable=False)
    class Decision(models.TextChoices):
        ON_TIME = 'ON_TIME', 'Đúng giờ'
        LATE = 'LATE', 'Đi muộn'
        ABSENT = 'ABSENT', 'Vắng không phép'
        EXCUSED = 'EXCUSED', 'Được miễn đánh giá'

    assignment = models.ForeignKey(DriverVehicleAssignment, on_delete=models.PROTECT, related_name='shifts')
    second_assignment = models.ForeignKey(DriverVehicleAssignment, null=True, blank=True,
                                         on_delete=models.PROTECT, related_name='shared_shifts')
    second_acknowledged_at = models.DateTimeField(null=True, blank=True)
    second_explanation = models.TextField(blank=True)
    second_explained_at = models.DateTimeField(null=True, blank=True)
    start_at = models.DateTimeField()
    # Keep the existing column/API form name; this is an estimate, never an auto-close time.
    end_at = models.DateTimeField(verbose_name='Dự kiến kết thúc')
    early_minutes = models.PositiveSmallIntegerField(default=15)
    grace_minutes = models.PositiveSmallIntegerField(default=5)
    note = models.TextField(blank=True)
    cancelled = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True, editable=False)
    closed_by = models.ForeignKey('accounts.User', null=True, blank=True, on_delete=models.SET_NULL,
                                  related_name='closed_driving_shifts', editable=False)
    # Older deployed workers may omit this newly added column in their INSERT.
    close_reason = models.TextField(blank=True, default='', db_default='', editable=False)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    explanation = models.TextField(blank=True)
    explained_at = models.DateTimeField(null=True, blank=True)
    decision = models.CharField(max_length=10, choices=Decision.choices, blank=True)
    admin_response = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewer = models.ForeignKey('accounts.User', null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['start_at', 'pk']
        indexes = [models.Index(fields=['start_at'], name='shift_start_idx')]
        constraints = [models.CheckConstraint(condition=models.Q(end_at__gt=models.F('start_at')), name='shift_end_after_start')]

    def clean(self):
        super().clean()
        if not self.start_at or not self.end_at or not self.assignment_id:
            return
        if self.end_at <= self.start_at:
            raise ValidationError('Giờ dự kiến kết thúc phải sau giờ bắt đầu.')
        if self.early_minutes > 120 or self.grace_minutes > 60:
            raise ValidationError('Cho phép sớm tối đa 120 phút, trễ tối đa 60 phút.')
        if self.cancelled:
            return
        assignment = self.assignment
        assignments = [assignment]
        if self.second_assignment_id:
            second = self.second_assignment
            if second.vehicle_id != assignment.vehicle_id:
                raise ValidationError('Hai tài xế trong một ca phải được phân công cùng xe.')
            if second.driver_id == assignment.driver_id:
                raise ValidationError('Cần chọn hai tài xế khác nhau.')
            assignments.append(second)
        for member in assignments:
            if member.cancelled_at or self.start_at < member.start_at or (member.end_at and self.end_at > member.end_at):
                raise ValidationError('Ca phải nằm trong thời gian phân công xe của từng tài xế.')
        conflicts = type(self).objects.overlapping(self.start_at, self.end_at).exclude(pk=self.pk)
        if self.replaces_id:
            conflicts = conflicts.exclude(pk=self.replaces_id)
        drivers = [member.driver_id for member in assignments]
        if conflicts.filter(models.Q(assignment__driver_id__in=drivers)
                            | models.Q(second_assignment__driver_id__in=drivers)
                            | models.Q(assignment__vehicle_id=assignment.vehicle_id)).exists():
            raise ValidationError('Tài xế hoặc xe đã có ca trùng thời gian.')

    def __str__(self):
        return f'Ca #{self.pk} · {self.assignment}'

    @property
    def expected_end_at(self):
        return self.end_at


class DrivingTrip(models.Model):
    class Status(models.TextChoices):
        ACTIVE = 'ACTIVE', 'Đang diễn ra'
        COMPLETED = 'COMPLETED', 'Đã hoàn tất'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    shift = models.OneToOneField(DrivingShift, on_delete=models.PROTECT, related_name='trip')
    vehicle = models.ForeignKey('vehicles.Vehicle', on_delete=models.PROTECT, related_name='driving_trips')
    source_device = models.ForeignKey('vehicles.Device', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='driving_trips')
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    started_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    completion_reason = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['vehicle'], condition=models.Q(status='ACTIVE'), name='one_active_trip_per_vehicle'),
            models.CheckConstraint(condition=(models.Q(status='ACTIVE', completed_at__isnull=True)
                | models.Q(status='COMPLETED', completed_at__isnull=False, completed_at__gte=models.F('started_at'))),
                name='trip_consistent_times_status'),
        ]

    def clean(self):
        if self.shift_id and self.vehicle_id != self.shift.assignment.vehicle_id:
            raise ValidationError('Xe của chuyến phải khớp với ca lái.')

    def __str__(self):
        return f'Chuyến {self.pk} · Ca #{self.shift_id}'


class TripEvent(models.Model):
    trip = models.ForeignKey(DrivingTrip, on_delete=models.PROTECT, related_name='events')
    session = models.ForeignKey(DrivingSession, on_delete=models.PROTECT, related_name='trip_events')
    source_device = models.ForeignKey('vehicles.Device', on_delete=models.PROTECT)
    event_id = models.UUIDField(null=True, blank=True)
    event = models.CharField(max_length=24)
    reason = models.CharField(max_length=200, blank=True)
    response = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['source_device', 'event_id'], name='device_trip_event_unique')]


class ShiftAudit(models.Model):
    shift = models.ForeignKey(DrivingShift, null=True, blank=True, on_delete=models.SET_NULL, related_name='audits')
    actor = models.ForeignKey('accounts.User', null=True, on_delete=models.SET_NULL)
    actor_name = models.CharField(max_length=150)
    action = models.CharField(max_length=30)
    reason = models.TextField(blank=True)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']
