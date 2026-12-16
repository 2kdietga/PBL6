"""Pi uploads a finished MP4 with its own Cloudinary keys, then reports one event.

Call from a persistent outbox worker. Keep event, MP4 and timestamps unchanged
on retries. No upload grant, JPEG, initiate or complete request is used.
"""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import cloudinary.exceptions
import cloudinary.uploader
import requests


class VideoAPIError(Exception):
    def __init__(self, code, retryable=False, retry_after=30):
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        super().__init__(code)


class VideoClient:
    def __init__(self, server_url, device_key, device_code, *, cloud_name, api_key, api_secret,
                 delivery_type='upload'):
        self.base = server_url.rstrip('/')
        if urlsplit(self.base).scheme != 'https':
            raise ValueError('Use an HTTPS web server.')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', device_code):
            raise ValueError('Invalid DEVICE_CODE.')
        if delivery_type not in ('upload', 'authenticated'):
            raise ValueError('Use upload or authenticated delivery.')
        if not all((cloud_name, api_key, api_secret)):
            raise ValueError('Cloudinary configuration is required on Pi.')
        self.headers = {'Authorization': f'Bearer {device_key}'}
        self.device_code = device_code
        self.delivery_type = delivery_type
        self.cloud = {'cloud_name': cloud_name, 'api_key': api_key, 'api_secret': api_secret, 'secure': True}

    @classmethod
    def from_env(cls):
        return cls(os.environ['WEB_SERVER_URL'], os.environ['DEVICE_API_KEY'], os.environ['DEVICE_CODE'],
            cloud_name=os.environ['CLOUDINARY_CLOUD_NAME'], api_key=os.environ['CLOUDINARY_API_KEY'],
            api_secret=os.environ['CLOUDINARY_API_SECRET'],
            delivery_type=os.getenv('CLOUDINARY_VIDEO_DELIVERY_TYPE', 'upload'))

    def report(self, event, started_at, ended_at):
        """Notify Django about an already-uploaded video; retry this after a lost ACK."""
        event = dict(event)
        event_id = str(UUID(str(event['event_id'])))
        event['event_id'] = event_id
        event['video'] = {
            'public_id': f'savelife/violation-videos/{self.device_code}/{event_id}',
            'started_at': started_at, 'ended_at': ended_at, 'delivery_type': self.delivery_type,
        }
        try:
            response = requests.post(self.base + '/api/v1/device/violations/', json=event,
                headers=self.headers, timeout=(5, 35), allow_redirects=False)
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError()
        except (requests.RequestException, ValueError):
            raise VideoAPIError('NETWORK_OR_RESPONSE_ERROR', True) from None
        if not response.ok:
            code = result.get('code', 'HTTP_ERROR')
            raise VideoAPIError(code, response.status_code >= 500 or response.status_code == 429
                or code == 'VIDEO_NOT_UPLOADED', result.get('retry_after_seconds') or 30)
        if result.get('code') not in ('VIOLATION_RECORDED', 'EVENT_ALREADY_RECORDED'):
            raise VideoAPIError('INVALID_SERVER_RESPONSE', True)
        try:
            evidence_id = result['data']['evidence_id']
            if type(evidence_id) is not int or evidence_id <= 0:
                raise ValueError()
            return evidence_id
        except (KeyError, TypeError, ValueError):
            raise VideoAPIError('INVALID_SERVER_RESPONSE', True) from None

    def upload(self, event, clip_path, started_at, ended_at):
        """Upload directly, then return evidence_id after Django saves the event.

        For a persistent two-step outbox, call upload_clip(), save UPLOADED, then
        call report(). Notification retries do not need to resend the MP4.
        """
        self.upload_clip(event['event_id'], clip_path)
        return self.report(event, started_at, ended_at)

    def upload_clip(self, event_id, clip_path):
        """Upload using local credentials and return the deterministic public ID."""
        event_id = str(UUID(str(event_id)))
        clip = Path(clip_path)
        if not clip.is_file() or clip.suffix.lower() != '.mp4' or not 0 < clip.stat().st_size <= 20 * 1024 * 1024:
            raise VideoAPIError('INVALID_LOCAL_CLIP')
        public_id = f'savelife/violation-videos/{self.device_code}/{event_id}'
        try:
            result = cloudinary.uploader.upload(str(clip), resource_type='video', type=self.delivery_type,
                public_id=public_id, overwrite=False, allowed_formats=['mp4'], timeout=120, **self.cloud)
        except cloudinary.exceptions.Error as exc:
            status = getattr(exc, 'http_code', None)
            raise VideoAPIError('CLOUDINARY_UPLOAD_FAILED', status not in (400, 401, 403, 404, 415, 422)) from None
        except (OSError, requests.RequestException):
            raise VideoAPIError('UPLOAD_NETWORK_ERROR', True) from None
        if not isinstance(result, dict) or result.get('public_id', public_id) != public_id:
            raise VideoAPIError('INVALID_UPLOAD_RESPONSE', True)
        return public_id
