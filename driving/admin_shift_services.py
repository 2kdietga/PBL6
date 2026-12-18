from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from accounts.concurrency import require_revision
from .models import DrivingShift, DrivingTrip, ShiftAudit
from .shift_services import lock_assignments, require_admin, snapshot


@transaction.atomic
def close_shift(pk, version, user, reason):
    require_admin(user)
    reason = (reason or '').strip()
    if not reason or len(reason) > 2000:
        raise ValidationError('Nhập lý do kết thúc ca từ 1 đến 2000 ký tự.')
    original = DrivingShift.objects.get(pk=pk)
    # The vehicle lock also serializes Pi start/end/event requests. A new session
    # cannot slip in between the running-session check and closing the shift.
    lock_assignments([original.assignment_id, original.second_assignment_id])
    shift = DrivingShift.objects.select_for_update().get(pk=pk)
    require_revision(version, shift)
    trip = DrivingTrip.objects.select_for_update().filter(shift=shift).first()
    if shift.cancelled or shift.closed_at or (trip and trip.status == 'COMPLETED'):
        raise ValidationError('Ca đã hủy hoặc đã kết thúc. Vui lòng tải lại trang.')
    if shift.sessions.filter(status='STARTED').exists():
        raise ValidationError('Không thể kết thúc ca vì còn phiên lái đang chạy. Cần kết thúc phiên trước.')
    before = snapshot(shift)
    before['trip_status'] = trip.status if trip else None
    last = shift.sessions.filter(ended_at__isnull=False).order_by('-ended_at').first()
    ended_at = max(value for value in (timezone.now(), trip.started_at if trip else None, last.ended_at if last else None) if value is not None)
    if trip:
        trip.status = 'COMPLETED'
        trip.completed_at = ended_at
        trip.completion_reason = f'admin:{user.username}: {reason}'[:200]
        trip.save(update_fields=['status', 'completed_at', 'completion_reason', 'updated_at'])
    # No fabricated trip/session when closing an unused or legacy shift.
    shift.closed_at, shift.closed_by, shift.close_reason = ended_at, user, reason
    shift.save(update_fields=['closed_at', 'closed_by', 'close_reason', 'updated_at'])
    after = snapshot(shift)
    after['trip_status'] = trip.status if trip else None
    after['trip_id'] = str(trip.pk) if trip else None
    ShiftAudit.objects.create(shift=shift, actor=user, actor_name=user.username,
                              action='Kết thúc ca', reason=reason, before=before, after=after)
    return shift
