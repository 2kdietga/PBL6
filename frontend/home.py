"""Home pages: what needs doing first, then today's schedule."""
from datetime import datetime, time, timedelta

from django.urls import reverse
from django.utils import timezone

from accounts.models import DriverProfile
from driving.models import DrivingSession
from driving.shift_views import calendar_items, visible
from violations.models import Violation
from .navigation import pending_counts

LICENSE_WARNING_DAYS = 30


def task(title, detail, url, *, count=None, urgent=False, action='Xem'):
    return {'title': title, 'detail': detail, 'url': url, 'count': count, 'urgent': urgent, 'action': action}


def admin_home(user):
    counts = pending_counts()
    tasks = []
    if counts['violations']:
        high = Violation.objects.filter(status='PENDING', severity='HIGH').count()
        tasks.append(task('Vi phạm chờ xác nhận', f'{high} mức nghiêm trọng' if high else 'Xem video rồi quyết định',
                          reverse('frontend:violations') + '?view=events', count=counts['violations'], urgent=bool(high), action='Duyệt'))
    if counts['appeals']:
        tasks.append(task('Kháng cáo chờ trả lời', 'Tài xế đang chờ phản hồi',
                          reverse('frontend:appeals') + '?status=PENDING', count=counts['appeals'], action='Trả lời'))
    if counts['drivers']:
        tasks.append(task('Hồ sơ tài xế chờ duyệt', 'Kiểm tra thông tin, GPLX và khuôn mặt',
                          reverse('frontend:drivers') + '?status=PENDING', count=counts['drivers'], action='Duyệt'))
    start = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    today = visible(user).filter(
        start_at__lt=start + timedelta(days=1), end_at__gt=start, cancelled=False)
    driving = DrivingSession.objects.filter(status='STARTED').select_related('assignment__driver', 'vehicle')
    return {'tasks': tasks, 'today_shifts': calendar_items(today[:10]), 'today_count': today.count(),
            'driving': driving.order_by('-started_at')[:6], 'driving_count': driving.count()}


def driver_tasks(driver, shifts):
    profile_url, license_url = reverse('frontend:profile'), reverse('frontend:license')
    if driver is None:
        return [task('Điền hồ sơ tài xế', 'Cần có hồ sơ được duyệt trước khi nhận xe', profile_url, urgent=True, action='Bắt đầu')]
    tasks = []
    license = getattr(driver, 'driver_license', None)
    face = getattr(driver, 'face_profile', None)
    if driver.approval_status == 'REJECTED':
        tasks.append(task('Hồ sơ bị từ chối', driver.rejection_reason or 'Sửa thông tin rồi gửi lại', profile_url, urgent=True, action='Sửa'))
    if license is None:
        tasks.append(task('Bổ sung giấy phép lái xe', 'Nhập thông tin và chụp hai mặt', license_url, urgent=True, action='Bổ sung'))
    elif license.status == 'REJECTED':
        tasks.append(task('GPLX bị từ chối', license.rejection_reason or 'Sửa thông tin rồi gửi lại', license_url, urgent=True, action='Sửa'))
    elif license.expiry_date <= timezone.localdate() + timedelta(days=LICENSE_WARNING_DAYS):
        expired = license.expiry_date < timezone.localdate()
        tasks.append(task('GPLX đã hết hạn' if expired else 'GPLX sắp hết hạn', f'Hạn dùng đến {license.expiry_date:%d/%m/%Y}',
                          license_url, urgent=expired, action='Cập nhật'))
    job = getattr(driver, 'face_job', None)
    if not (job and job.status in ('QUEUED', 'RUNNING')):
        if face is None:
            tasks.append(task('Bổ sung ảnh khuôn mặt', 'Dùng để nhận diện khi bắt đầu lái', profile_url, urgent=True, action='Bổ sung'))
        elif face.approval_status == 'REJECTED':
            tasks.append(task('Ảnh khuôn mặt bị từ chối', face.rejection_reason or 'Chọn ảnh mới rồi gửi lại', profile_url, urgent=True, action='Sửa'))
    waiting = [shift for shift in shifts if not (
        shift.second_acknowledged_at if shift.second_assignment_id and shift.second_assignment.driver_id == driver.pk
        else shift.acknowledged_at)]
    if waiting:
        # One row for the nearest shift; the next one takes its place once confirmed.
        shift, start = waiting[0], timezone.localtime(waiting[0].start_at)
        tasks.append(task('Xác nhận đã nhận lịch', f'Gần nhất: {start:%H:%M} ngày {start:%d/%m} · {shift.assignment.vehicle.license_plate}',
                          reverse('frontend:shift-detail', args=[shift.pk]), count=len(waiting), action='Xác nhận'))
    recent = Violation.objects.filter(session__assignment__driver=driver, status='APPROVED', appeal__isnull=True,
                                      updated_at__gte=timezone.now() - timedelta(days=7))
    count = recent.count()
    if count:
        tasks.append(task('Vi phạm mới được xác nhận', 'Xem lại và kháng cáo nếu không đúng',
                          reverse('frontend:violations') + '?status=APPROVED', count=count))
    return tasks


def driver_home(user):
    driver = DriverProfile.objects.select_related('driver_license', 'face_profile', 'face_job').filter(user=user).first()
    upcoming = list(visible(user).filter(end_at__gt=timezone.now(), cancelled=False, closed_at__isnull=True)
                    .exclude(trip__status='COMPLETED').order_by('start_at')[:5])
    return {'driver': driver, 'tasks': driver_tasks(driver, upcoming), 'upcoming': calendar_items(upcoming)}
