import json
from uuid import UUID

from .device_api import device_endpoint, reply
from .device_protocol import DeviceAPIError
from .trip_services import process_event


@device_endpoint('POST', require_ready=False)
def event(request):
    if request.content_type != 'application/json':
        raise DeviceAPIError('INVALID_JSON', 'Gửi Content-Type application/json.', 415)
    try:
        if int(request.META.get('CONTENT_LENGTH') or 0) > 8192 or len(request.body) > 8192:
            raise DeviceAPIError('EVENT_TOO_LARGE', 'Sự kiện tối đa 8 KiB.', 413)
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError
        name = payload.get('event')
        if name == 'SESSION_STARTED':
            raise DeviceAPIError('FACE_VERIFICATION_REQUIRED', 'Mở phiên bằng ảnh tại /api/v1/device/sessions/start/.', 409)
        if not isinstance(name, str) or name not in ('DRIVER_SWITCHED', 'SESSION_ENDED', 'TRIP_COMPLETED'):
            raise ValueError
        if payload.get('device_code', request.device.device_code) != request.device.device_code:
            raise DeviceAPIError('DEVICE_CODE_MISMATCH', 'device_code không khớp thiết bị đã xác thực.', 403)
        trip_id = UUID(str(payload['trip_id']))
        session_id = payload['session_id']
        if isinstance(session_id, bool) or not isinstance(session_id, int) or not 0 < session_id < 2**63:
            raise ValueError
        reason = payload.get('reason', '')
        if not isinstance(reason, str) or len(reason) > 200:
            raise ValueError
        event_id = UUID(str(payload['event_id'])) if payload.get('event_id') is not None else None
    except (ValueError, KeyError, UnicodeDecodeError, TypeError):
        raise DeviceAPIError('INVALID_EVENT', 'Kiểm tra event, trip_id UUID, session_id số nguyên và reason tối đa 200 ký tự.')
    data = process_event(request.device, trip_id=trip_id, session_id=session_id, event=name, reason=reason, event_id=event_id)
    return reply(request, name, 'Đã hoàn tất chuyến và đóng phiên hiện tại.' if name == 'TRIP_COMPLETED' else 'Đã kết thúc lượt lái, chuyến vẫn tiếp tục.', data=data)
