"""Scheduling and attendance. All mutations use the same driver/vehicle/assignment lock order."""
import math
from datetime import datetime, time, timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Min, Q, F
from django.utils import timezone

from accounts.concurrency import require_revision
from accounts.models import DriverProfile
from vehicles.models import Vehicle, DriverVehicleAssignment
from .models import DrivingShift, ShiftAudit
from .device_protocol import DeviceAPIError


def attendance(shift, now=None):
    now = now or timezone.now()
    sessions = list(shift.sessions.all())
    first = min((s.started_at for s in sessions), default=None)
    last = max((s.ended_at for s in sessions if s.ended_at), default=None)
    active = any(s.status == 'STARTED' for s in sessions)
    trip = getattr(shift, 'trip', None)
    trip_active = bool(trip and trip.status == 'ACTIVE')
    completed = bool(shift.closed_at or (trip and trip.status == 'COMPLETED'))
    late = max(0, math.ceil((first - shift.start_at).total_seconds() / 60)) if first else 0
    punctuality = 'LATE' if first and first > shift.start_at + timedelta(minutes=shift.grace_minutes) else 'ON_TIME'
    if shift.cancelled:
        label = 'Nhầm phân công · đã điều chỉnh' if hasattr(shift, 'replacement') else 'Đã hủy'
    elif shift.closed_at:
        label = 'Admin đã kết thúc ca'
    elif shift.decision:
        label = shift.get_decision_display()
    elif first:
        label = 'Đi muộn' if punctuality == 'LATE' else 'Đúng giờ'
    elif now < shift.start_at:
        label = 'Sắp đến ca'
    elif now < shift.end_at:
        label = 'Chưa bắt đầu'
    else:
        label = 'Nghi vắng · chờ xác nhận'
    if shift.cancelled:
        activity = label
    elif shift.closed_at:
        activity = 'Đã kết thúc ca bởi admin'
    elif completed:
        activity = 'Đã hoàn tất chuyến'
    elif trip_active:
        activity = 'Đang lái' if active else 'Chờ tài xế tiếp theo · chuyến vẫn mở'
        if now >= shift.end_at:
            activity += ' · quá giờ dự kiến'
    elif active:
        activity = 'Đang lái · chưa có dữ liệu chuyến'
    elif now < shift.end_at:
        activity = 'Chưa đến giờ' if now < shift.start_at and not first else 'Đang nghỉ / chưa mở phiên'
    elif last:
        activity = 'Phiên cũ đã đóng · chưa có xác nhận kết thúc chuyến'
    else:
        activity = 'Chưa có dữ liệu phiên'
    return dict(label=label, activity=activity, first=first, last=last, late_minutes=late,
                punctuality=punctuality if first else 'ABSENT', count=len(sessions), active=active,
                trip=trip, trip_active=trip_active, completed=completed,
                can_review=not shift.cancelled and not shift.decision and not active and not trip_active
                           and (completed or now >= shift.end_at))


def snapshot(shift):
    return {field: (value.isoformat() if hasattr(value, 'isoformat') else value)
            for field in ('assignment_id', 'second_assignment_id', 'second_acknowledged_at',
                          'second_explanation', 'second_explained_at', 'start_at', 'end_at', 'early_minutes', 'grace_minutes', 'note',
                          'cancelled', 'decision', 'admin_response', 'explanation', 'acknowledged_at', 'replaces_id',
                          'closed_at', 'closed_by_id', 'close_reason')
            for value in [getattr(shift, field)]}


def audit(shift, user, action, before, reason=''):
    ShiftAudit.objects.create(shift=shift, actor=user, actor_name=user.username, action=action,
                              reason=reason, before=before, after=snapshot(shift))


def require_admin(user):
    if not user.is_authenticated or not user.is_active or not (user.is_superuser or user.role == 'ADMIN'):
        raise PermissionDenied


def lock_assignment(pk):
    return lock_assignments([pk])[pk]


def lock_assignments(ids):
    ids = {pk for pk in ids if pk is not None}
    originals = list(DriverVehicleAssignment.objects.filter(pk__in=ids))
    list(DriverProfile.objects.select_for_update().filter(pk__in=[a.driver_id for a in originals]).order_by('pk'))
    list(Vehicle.objects.select_for_update().filter(pk__in=[a.vehicle_id for a in originals]).order_by('pk'))
    locked = {a.pk: a for a in DriverVehicleAssignment.objects.select_for_update().filter(pk__in=ids).order_by('pk')}
    if set(locked) != ids or any((a.driver_id, a.vehicle_id) != (locked[a.pk].driver_id, locked[a.pk].vehicle_id) for a in originals):
        raise ValidationError('Phân công đã thay đổi. Vui lòng tải lại.')
    return locked


@transaction.atomic
def save_shift(form, user):
    require_admin(user)
    shift = form.save(commit=False)
    original = DrivingShift.objects.get(pk=shift.pk) if shift.pk else None
    locked = lock_assignments([shift.assignment_id, shift.second_assignment_id,
                              original.assignment_id if original else None,
                              original.second_assignment_id if original else None])
    assignment = locked[shift.assignment_id]
    before = {}
    if shift.pk:
        old = DrivingShift.objects.select_for_update().get(pk=shift.pk)
        require_revision(form.cleaned_data.get('version'), old)
        if old.assignment_id != assignment.pk:
            raise ValidationError('Không đổi phân công của ca. Hãy hủy và tạo ca mới.')
        if old.cancelled or old.closed_at or old.decision or old.start_at <= timezone.now() or old.sessions.exists():
            raise ValidationError('Ca đã bắt đầu hoặc đã xử lý không được sửa lịch. Hãy dùng giải trình để ghi nhận ngoại lệ.')
        before = snapshot(old)
        shift.acknowledged_at = None
        shift.second_acknowledged_at = None
        if old.second_assignment_id != shift.second_assignment_id:
            shift.second_explanation = ''
            shift.second_explained_at = None
    if shift.start_at <= timezone.now():
        raise ValidationError('Cần lên lịch trước giờ bắt đầu ca.')
    shift.assignment = assignment
    shift.second_assignment = locked.get(shift.second_assignment_id)
    shift.full_clean()
    shift.save()
    audit(shift, user, 'Cập nhật lịch' if before else 'Tạo ca', before, form.cleaned_data.get('reason', ''))
    return shift


@transaction.atomic
def delete_shift(pk, version, user):
    require_admin(user)
    original = DrivingShift.objects.get(pk=pk)
    lock_assignments([original.assignment_id, original.second_assignment_id])
    shift = DrivingShift.objects.select_for_update().get(pk=pk)
    require_revision(version, shift)
    if shift.closed_at:
        raise ValidationError('Ca đã kết thúc; giữ lại lịch sử, không được xóa.')
    if shift.sessions.exists():
        raise ValidationError('Không thể xóa lịch đã có phiên lái, kể cả phiên đã kết thúc.')
    ShiftAudit.objects.create(shift=shift, actor=user, actor_name=user.username,
        action='Xóa lịch', before={'id': shift.pk, **snapshot(shift)}, after={},
        reason=f'Xóa ca #{shift.pk} chưa có phiên lái.')
    # Keep audit history and any replacement shift; sessions retain PROTECT.
    shift.delete()


@transaction.atomic
def correct_shift(pk, form, user):
    require_admin(user)
    original = DrivingShift.objects.get(pk=pk)
    target_id = form.cleaned_data['assignment'].pk
    second = form.cleaned_data.get('second_assignment')
    # Lock both sets of resources in a deterministic order before assignments/shifts.
    locked = lock_assignments([original.assignment_id, original.second_assignment_id, target_id, second.pk if second else None])
    old = DrivingShift.objects.select_for_update().get(pk=pk)
    require_revision(form.cleaned_data.get('version'), old)
    if old.cancelled or old.closed_at or old.decision or hasattr(old, 'replacement'):
        raise ValidationError('Ca đã được xử lý, không thể điều chỉnh.')
    if old.sessions.filter(Q(status='STARTED') | Q(ended_at__isnull=True)).exists():
        raise ValidationError('Cần kết thúc tất cả phiên lái trước khi điều chỉnh lịch.')
    if getattr(old, 'trip', None) and old.trip.status == 'ACTIVE':
        raise ValidationError('Chuyến vẫn đang mở. Cần tài xế xác nhận kết thúc chuyến trước khi điều chỉnh lịch.')
    reason = (form.cleaned_data.get('reason') or '').strip()
    if not reason or len(reason) > 2000:
        raise ValidationError('Cần nhập lý do nhầm phân công từ 1 đến 2000 ký tự.')
    new = form.save(commit=False)
    if new.pk or new.start_at <= timezone.now():
        raise ValidationError('Ca thay thế phải là ca mới và bắt đầu trong tương lai.')
    before = snapshot(old)
    old.cancelled = True
    old.admin_response = reason
    old.save(update_fields=['cancelled', 'admin_response', 'updated_at'])
    new.assignment = locked[target_id]
    new.second_assignment = locked.get(second.pk if second else None)
    new.replaces = old
    new.full_clean()
    new.save()
    audit(old, user, 'Điều chỉnh nhầm phân công', before, f'{reason}\nCa thay thế: #{new.pk}')
    audit(new, user, 'Tạo ca thay thế', {}, f'{reason}\nThay thế ca: #{old.pk}')
    return new


@transaction.atomic
def shift_action(pk, data, user):
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    original = DrivingShift.objects.get(pk=pk)
    locked = lock_assignments([original.assignment_id, original.second_assignment_id])
    shift = DrivingShift.objects.select_for_update().get(pk=pk)
    require_revision(data.get('version'), shift)
    if shift.closed_at and data.get('action') != 'review':
        raise ValidationError('Ca đã được admin kết thúc, không thể thay đổi.')
    before = snapshot(shift)
    action = data.get('action')
    if action in ('acknowledge', 'explain'):
        second_driver = bool(shift.second_assignment_id and locked.get(shift.second_assignment_id)
                             and locked[shift.second_assignment_id].driver.user_id == user.pk)
        if shift.assignment_id not in locked or (locked[shift.assignment_id].driver.user_id != user.pk and not second_driver):
            raise PermissionDenied
        prefix = 'second_' if second_driver else ''
        if shift.cancelled or shift.decision:
            raise ValidationError('Ca đã được xử lý, không thể thay đổi.')
        if action == 'acknowledge':
            if getattr(shift, prefix + 'acknowledged_at'):
                raise ValidationError('Bạn đã nhận lịch này.')
            setattr(shift, prefix + 'acknowledged_at', timezone.now())
        else:
            content = (data.get('explanation') or '').strip()
            if not content or len(content) > 5000:
                raise ValidationError('Nhập giải trình từ 1 đến 5000 ký tự.')
            setattr(shift, prefix + 'explanation', content)
            setattr(shift, prefix + 'explained_at', timezone.now())
    else:
        require_admin(user)
        reason = (data.get('response') or '').strip()
        if not reason or len(reason) > 5000:
            raise ValidationError('Cần nhập lý do hoặc phản hồi từ 1 đến 5000 ký tự.')
        if action == 'cancel':
            if shift.cancelled or shift.decision or shift.sessions.exists():
                raise ValidationError('Không thể hủy ca đã có phiên hoặc đã được xử lý.')
            shift.cancelled = True
            shift.admin_response = reason
        elif action == 'review':
            actual = attendance(shift)
            if not actual['can_review']:
                raise ValidationError('Chỉ chốt đánh giá sau khi hoàn tất chuyến; ca chưa chạy chỉ đánh giá sau giờ dự kiến kết thúc.')
            decision = data.get('decision')
            if decision not in (actual['punctuality'], 'EXCUSED'):
                raise ValidationError('Kết luận phải khớp dữ liệu giờ bắt đầu hoặc chọn miễn đánh giá có lý do.')
            shift.decision, shift.admin_response = decision, reason
            shift.reviewed_at, shift.reviewer = timezone.now(), user
        else:
            raise ValidationError('Thao tác không hợp lệ.')
    shift.save()
    labels = {'acknowledge': 'Nhận lịch', 'explain': 'Gửi giải trình', 'cancel': 'Hủy ca', 'review': 'Chốt đánh giá'}
    audit(shift, user, labels[action], before, shift.admin_response if action in ('cancel', 'review') else '')
    return shift


def select_shift(assignment, now):
    rows = list(DrivingShift.objects.select_for_update(of=('self',)).filter(Q(assignment=assignment) | Q(second_assignment=assignment), cancelled=False,
                closed_at__isnull=True, decision='', start_at__lte=now + timedelta(minutes=120)).exclude(trip__status='COMPLETED').order_by('-start_at', '-pk'))
    current = [s for s in rows if s.start_at <= now < s.end_at]
    upcoming = [s for s in rows if s.start_at > now >= s.start_at - timedelta(minutes=s.early_minutes)]
    overdue = [s for s in rows if s.end_at <= now]
    # Estimates guide first-start selection; an overdue latest shift is still usable.
    candidates = current or upcoming or overdue[:1]
    if not candidates:
        raise DeviceAPIError('NO_SCHEDULED_SHIFT', 'Ngoài ca lái được giao. Vui lòng kiểm tra lịch hoặc liên hệ quản trị viên.', 403, 'CONTACT_ADMIN')
    if len(candidates) > 1:
        raise DeviceAPIError('SHIFT_AMBIGUOUS', 'Có nhiều ca phù hợp. Cần quản trị viên kiểm tra.', 409, 'CONTACT_ADMIN')
    return candidates[0]


def monthly_summary(driver, month):
    return monthly_summaries([driver.pk], month)[driver.pk]


def monthly_summaries(driver_ids, month):
    start = timezone.make_aware(datetime.combine(month.replace(day=1), time.min))
    next_month = start.replace(year=start.year+1, month=1) if start.month == 12 else start.replace(month=start.month+1)
    result = {pk: dict(total=0, due=0, performed=0, pending=0, shared=0, ON_TIME=0, LATE=0, ABSENT=0, EXCUSED=0, late_minutes=0)
              for pk in driver_ids}
    rows = DrivingShift.objects.filter(Q(assignment__driver_id__in=driver_ids) | Q(second_assignment__driver_id__in=driver_ids), cancelled=False,
        start_at__gte=start, start_at__lt=next_month).order_by().values(
            'pk', 'assignment__driver_id', 'second_assignment__driver_id', 'start_at', 'end_at', 'decision', 'trip__status', 'closed_at').annotate(
                first_start=Min('sessions__started_at'), session_count=Count('sessions'),
                first_count=Count('sessions', filter=Q(sessions__assignment_id=F('assignment_id'))),
                second_count=Count('sessions', filter=Q(sessions__assignment_id=F('second_assignment_id'))))
    now = timezone.now()
    for shift in rows:
        if shift['trip__status'] == 'ACTIVE':
            # Still running, even after the estimate: do not classify as a finished shift.
            for driver_id in (shift['assignment__driver_id'], shift['second_assignment__driver_id']):
                if driver_id in result:
                    result[driver_id]['total'] += 1
                    if shift['second_assignment__driver_id']:
                        result[driver_id]['shared'] += 1
            continue
        if shift['second_assignment__driver_id']:
            for driver_id, count_key in ((shift['assignment__driver_id'], 'first_count'),
                                         (shift['second_assignment__driver_id'], 'second_count')):
                if driver_id not in result:
                    continue
                counts = result[driver_id]
                counts['total'] += 1
                counts['shared'] += 1
                if shift['closed_at'] or shift['trip__status'] == 'COMPLETED' or shift['end_at'] <= now:
                    counts['due'] += 1
                    counts['performed'] += bool(shift[count_key])
            continue
        counts = result[shift['assignment__driver_id']]
        counts['total'] += 1
        if not shift['closed_at'] and shift['trip__status'] != 'COMPLETED' and shift['end_at'] > now:
            continue
        counts['due'] += 1
        if shift['session_count']:
            counts['performed'] += 1
        if shift['decision']:
            counts[shift['decision']] += 1
            if shift['decision'] == 'LATE' and shift['first_start']:
                counts['late_minutes'] += max(0, math.ceil((shift['first_start']-shift['start_at']).total_seconds()/60))
        else:
            counts['pending'] += 1
    for counts in result.values():
        assessed = counts['ON_TIME'] + counts['LATE'] + counts['ABSENT']
        counts['assessed'] = assessed
        counts['rate'] = round(counts['ON_TIME'] * 100 / assessed, 1) if assessed else None
    return result
