from django.db.models import Q
from django.utils import timezone

from driving.models import DrivingShift
from driving.shift_services import audit, snapshot


def revoke_driver_assignments(driver, actor):
    """Revoke assignments inside the transaction holding the account and driver locks."""
    now = timezone.now()
    assignments = driver.vehicle_assignments.filter(cancelled_at__isnull=True).filter(
        Q(end_at__isnull=True) | Q(end_at__gt=now)
    )
    assignment_ids = list(assignments.select_for_update().order_by('pk').values_list('pk', flat=True))
    if not assignment_ids:
        return

    affected_shifts = DrivingShift.objects.filter(
        Q(assignment_id__in=assignment_ids) | Q(second_assignment_id__in=assignment_ids),
    )
    shift_ids = list(affected_shifts.ending_after(now).select_for_update(of=('self',))
                     .order_by('pk').values_list('pk', flat=True))
    # A co-driver may have started a trip while we were waiting for the shift lock.
    shifts = DrivingShift.objects.ending_after(now).filter(
        pk__in=shift_ids, closed_at__isnull=True, decision='', sessions__isnull=True, trip__isnull=True,
    )
    reason = 'Tài khoản tài xế trong ca đã bị vô hiệu hóa.'
    for shift in shifts:
        before = snapshot(shift)
        shift.cancelled = True
        shift.admin_response = reason
        shift.save(update_fields=['cancelled', 'admin_response', 'updated_at'])
        audit(shift, actor, 'Hủy ca', before, reason)

    # A running trip retains its shift and sessions, even after assignment access ends.
    assignments = driver.vehicle_assignments.filter(pk__in=assignment_ids)
    assignments.filter(start_at__lt=now).update(end_at=now, updated_at=now)
    assignments.filter(start_at__gte=now).update(cancelled_at=now, updated_at=now)
