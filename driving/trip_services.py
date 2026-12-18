from django.db import transaction
from django.utils import timezone

from vehicles.models import DriverVehicleAssignment
from .device_protocol import DeviceAPIError
from .models import DrivingSession, DrivingTrip, TripEvent
from .session_services import locked_device, session_data


def trip_data(trip):
    latest = trip.sessions.order_by('-started_at', '-pk').first()
    return {
        'trip_id': str(trip.pk), 'shift_id': trip.shift_id, 'status': trip.status,
        'started_at': trip.started_at.isoformat(),
        'expected_end_at': trip.shift.end_at.isoformat(),
        'completed_at': trip.completed_at.isoformat() if trip.completed_at else None,
        'completion_reason': trip.completion_reason or None,
        'last_session_id': latest.pk if latest else None,
        'waiting_for_driver': trip.status == 'ACTIVE' and not trip.sessions.filter(status='STARTED').exists(),
    }


@transaction.atomic
def process_event(original_device, *, trip_id, session_id, event, reason='', event_id=None):
    if event not in ('DRIVER_SWITCHED', 'SESSION_ENDED', 'TRIP_COMPLETED'):
        raise DeviceAPIError('INVALID_EVENT', 'Sự kiện không hợp lệ.')
    device = locked_device(original_device, require_ready=False)
    trip = DrivingTrip.objects.select_for_update().filter(pk=trip_id, source_device=device, vehicle=device.vehicle).first()
    if trip is None:
        raise DeviceAPIError('TRIP_NOT_FOUND', 'Không tìm thấy chuyến của thiết bị.', 404)
    if event_id:
        receipt = TripEvent.objects.filter(source_device=device, event_id=event_id).first()
        if receipt:
            if receipt.trip_id != trip.pk or receipt.session_id != session_id or receipt.event != event or receipt.reason != reason:
                raise DeviceAPIError('EVENT_ID_CONFLICT', 'event_id đã dùng cho một nội dung khác.', 409)
            return receipt.response
    # Lock assignments before sessions, matching DrivingSession.save.
    session = DrivingSession.objects.filter(pk=session_id, trip=trip, source_device=device).first()
    if session is None:
        raise DeviceAPIError('SESSION_NOT_FOUND', 'Phiên không thuộc chuyến/thiết bị này.', 404)
    DriverVehicleAssignment.objects.select_for_update().get(pk=session.assignment_id)
    session = DrivingSession.objects.select_for_update().get(pk=session_id)
    if event == 'TRIP_COMPLETED':
        latest = trip.sessions.order_by('-started_at', '-pk').first()
        if latest.pk != session.pk:
            raise DeviceAPIError('STALE_TRIP_SESSION', 'Đã có phiên mới hơn. Đọc lại context trước khi kết thúc chuyến.', 409, 'REFRESH_CONTEXT')
    elif trip.status == 'COMPLETED':
        # Delayed switch/end must never reopen a completed trip.
        raise DeviceAPIError('TRIP_ALREADY_COMPLETED', 'Chuyến đã hoàn tất.', 409, 'REFRESH_CONTEXT')
    changed = False
    if session.status == 'STARTED':
        session.status, session.ended_at = 'ENDED', max(timezone.now(), session.started_at)
        session.end_reason = event
        session.save(update_fields=['status', 'ended_at', 'end_reason', 'updated_at'])
        changed = True
    if event == 'TRIP_COMPLETED' and trip.status != 'COMPLETED':
        trip.status = 'COMPLETED'
        trip.completed_at = max(timezone.now(), trip.started_at, session.ended_at)
        trip.completion_reason = reason
        trip.save(update_fields=['status', 'completed_at', 'completion_reason', 'updated_at'])
        changed = True
    data = {'event': event, 'trip': trip_data(trip), 'session': session_data(session), 'changed': changed}
    if changed or event_id:
        TripEvent.objects.create(trip=trip, session=session, source_device=device, event=event,
                                 reason=reason, event_id=event_id, response=data)
    return data
