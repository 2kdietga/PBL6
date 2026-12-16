"""Video-only Pi events: JSON metadata after a direct Cloudinary upload."""
import json
import logging
import math
from datetime import timedelta
from uuid import UUID

from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from driving.device_api import device_endpoint, reply
from driving.device_protocol import DeviceAPIError
from driving.models import DrivingSession
from driving.session_services import locked_device
from .models import Evidence, Violation, ViolationType, VideoUpload
from .video_api import parse_video, verify_video

EVENT_CLOCK_SKEW = timedelta(minutes=3)
MAX_EVENT_BYTES = 8192
FIELDS = {'event_id', 'session_id', 'violation_code', 'detected_at', 'confidence', 'video'}
logger = logging.getLogger(__name__)


def event_response(request, violation, *, created=False):
    upload = violation.video_upload
    return reply(request, 'VIOLATION_RECORDED' if created else 'EVENT_ALREADY_RECORDED',
        'Đã ghi nhận vi phạm và video, chờ quản trị viên xác nhận.' if created else 'Sự kiện và video đã được ghi nhận.',
        status=201 if created else 200,
        data={'violation_id': violation.pk, 'status': violation.status, 'evidence_id': upload.evidence_id,
              'video_state': upload.state})


def check_session(device, session_id, detected_at, *, lock=False, request_id=None):
    rows = DrivingSession.objects.select_for_update() if lock else DrivingSession.objects
    session = rows.filter(pk=session_id, source_device=device, vehicle_id=device.vehicle_id).first()
    if session is None:
        raise DeviceAPIError('SESSION_NOT_FOUND', 'Không tìm thấy phiên lái của thiết bị.', 404)
    now = timezone.now()
    age = (now - detected_at).total_seconds()
    if (age < -EVENT_CLOCK_SKEW.total_seconds() or age > 24 * 3600
            or detected_at < session.started_at - EVENT_CLOCK_SKEW
            or (session.ended_at is not None and detected_at > session.ended_at + EVENT_CLOCK_SKEW)):
        logger.warning('Violation rejected: code=INVALID_EVENT_TIME request_id=%s device_id=%s session_id=%s',
                       request_id, device.pk, session_id)
        raise DeviceAPIError('INVALID_EVENT_TIME',
            'Thời điểm vi phạm được lệch tối đa 3 phút trước/sau phiên và so với giờ server; không cũ quá 24 giờ.', 422)
    return session


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key')
        result[key] = value
    return result


def read_payload(request):
    if request.content_type != 'application/json':
        raise DeviceAPIError('JSON_REQUIRED', 'Gửi application/json chứa metadata sự kiện và video; không gửi ảnh.', 415)
    try:
        length = int(request.META.get('CONTENT_LENGTH') or 0)
    except (ValueError, TypeError):
        length = 0
    if length <= 0:
        raise DeviceAPIError('CONTENT_LENGTH_REQUIRED', 'Cần Content-Length.', 411)
    if length > MAX_EVENT_BYTES:
        raise DeviceAPIError('PAYLOAD_TOO_LARGE', 'JSON tối đa 8 KiB.', 413)
    try:
        raw = request.body
        if len(raw) > MAX_EVENT_BYTES:
            raise DeviceAPIError('PAYLOAD_TOO_LARGE', 'JSON tối đa 8 KiB.', 413)
        data = json.loads(raw, object_pairs_hook=unique_object)
        if not isinstance(data, dict) or set(data) != FIELDS:
            raise ValueError()
        return data
    except (ValueError, UnicodeError, RecursionError):
        raise DeviceAPIError('INVALID_PAYLOAD', 'Gửi event_id, session_id, violation_code, detected_at, confidence và video.')


def matching_retry(violation, data, video, session_id, detected_at, confidence):
    upload = getattr(violation, 'video_upload', None)
    # An admin can reclassify violation_type during review. A delivery retry must
    # preserve that decision rather than reject or overwrite it.
    matches = (violation.session_id == session_id and violation.detected_at == detected_at
               and violation.confidence == confidence)
    if upload:
        matches = (matches and upload.public_id == video['public_id']
                   and upload.started_at == video['started_at'] and upload.ended_at == video['ended_at']
                   and upload.state == 'ready' and upload.evidence_id is not None
                   and upload.evidence.authenticated == (video['delivery_type'] == 'authenticated'))
    if not matches:
        raise DeviceAPIError('EVENT_CONFLICT', 'event_id đã được dùng. Giữ nguyên metadata và video khi gửi lại.', 409)
    return bool(upload)


def process_event(request, data):
    try:
        event_id = UUID(data['event_id']) if isinstance(data['event_id'], str) else None
        session_id = data['session_id']
        confidence = data['confidence']
        raw_time = data['detected_at']
        detected_at = parse_datetime(raw_time) if isinstance(raw_time, str) and len(raw_time) <= 64 else None
        if (event_id is None or type(session_id) is not int or not 0 < session_id <= 9223372036854775807
                or type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1
                or not isinstance(data['violation_code'], str) or not 0 < len(data['violation_code']) <= 50
                or detected_at is None or timezone.is_naive(detected_at)):
            raise ValueError()
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise DeviceAPIError('INVALID_PAYLOAD', 'UUID, session_id, thời gian có múi giờ hoặc confidence không hợp lệ.')
    existing = Violation.objects.select_related('violation_type', 'video_upload__evidence').filter(
        source_device=request.device, event_id=event_id).first()
    if existing is None:
        check_session(request.device, session_id, detected_at, request_id=request.device_request_id)
    video = parse_video(data['video'], request.device, event_id, detected_at)
    if existing and matching_retry(existing, data, video, session_id, detected_at, confidence):
        return event_response(request, existing)
    if existing is not None:
        check_session(request.device, session_id, detected_at, request_id=request.device_request_id)
    kind = ViolationType.objects.filter(code=data['violation_code']).first()
    if kind is None:
        raise DeviceAPIError('UNKNOWN_VIOLATION_CODE', 'Mã loại vi phạm chưa được khai báo.', 422)
    asset = verify_video(video, request_id=request.device_request_id)
    # Network verification finishes before database locks. A retry never deletes an asset.
    with transaction.atomic():
        device = locked_device(request.device, require_ready=False)
        session = check_session(device, session_id, detected_at, lock=True, request_id=request.device_request_id)
        violation = Violation.objects.select_related('violation_type', 'video_upload__evidence').filter(
            source_device=device, event_id=event_id).first()
        if violation and matching_retry(violation, data, video, session_id, detected_at, confidence):
            return event_response(request, violation)
        created = violation is None
        if created:
            violation = Violation.objects.create(session=session, source_device=device, event_id=event_id,
                confidence=confidence, violation_type=kind, detected_at=detected_at, severity='MEDIUM', status='PENDING')
        evidence = Evidence.objects.create(violation=violation, type='VIDEO',
            authenticated=video['delivery_type'] == 'authenticated', url=asset['url'],
            cloudinary_public_id=video['public_id'], captured_at=video['started_at'])
        upload = VideoUpload.objects.create(violation=violation, public_id=video['public_id'], state='ready',
            started_at=video['started_at'], ended_at=video['ended_at'], evidence=evidence,
            duration=asset['duration'], size_bytes=asset['size_bytes'])
        violation.video_upload = upload
        return event_response(request, violation, created=created)


@device_endpoint('POST', require_ready=False)
def record(request):
    data = read_payload(request)
    try:
        return process_event(request, data)
    except DeviceAPIError as exc:
        logger.warning('Video event failed: code=%s http_status=%s request_id=%s device_id=%s',
                       exc.code, exc.status, request.device_request_id, request.device.pk)
        raise
    except DatabaseError as exc:
        logger.error('Could not persist video event; request_id=%s', request.device_request_id)
        raise DeviceAPIError('DATABASE_UNAVAILABLE', 'Chưa lưu được vi phạm. Gửi lại cùng event_id và video.',
                             503, 'RETRY_LATER', 5) from exc
