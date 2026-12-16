"""Upload an already-recorded clip. Call from a persistent outbox worker, not AI.

The JPEG event must have been acknowledged first. Keep the same local MP4 and
timestamps for every retry. No credentials are printed and no files are deleted.
"""
from pathlib import Path
from urllib.parse import urlsplit

import requests


class VideoAPIError(Exception):
    def __init__(self, code, retryable=False, retry_after=30):
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        super().__init__(code)


class VideoClient:
    def __init__(self, server_url, device_key):
        self.base = server_url.rstrip('/')
        if urlsplit(self.base).scheme != 'https':
            raise ValueError('Use an HTTPS web server.')
        self.headers = {'Authorization': f'Bearer {device_key}'}

    def _post(self, path, data=None):
        try:
            response = requests.post(self.base + path, headers=self.headers,
                json=data, timeout=(5, 35), allow_redirects=False)
            result = response.json()
            if not isinstance(result, dict):
                raise ValueError()
        except (requests.RequestException, ValueError):
            raise VideoAPIError('NETWORK_OR_RESPONSE_ERROR', True) from None
        if not response.ok:
            code = result.get('code', 'HTTP_ERROR')
            raise VideoAPIError(code, response.status_code >= 500 or response.status_code == 429
                                or code == 'VIDEO_NOT_UPLOADED', result.get('retry_after_seconds') or 30)
        return result

    def upload(self, event_id, clip_path, started_at, ended_at):
        """Return evidence_id only after server verification; caller marks job done.

        On VideoAPIError.retryable keep the job and retry with jitter/backoff.
        On a permanent error quarantine the job for inspection, never delete it.
        """
        from uuid import UUID
        event_id = str(UUID(str(event_id)))
        clip = Path(clip_path)
        if not clip.is_file() or not 0 < clip.stat().st_size <= 20 * 1024 * 1024:
            raise VideoAPIError('INVALID_LOCAL_CLIP')
        path = f'/api/v1/device/violations/{event_id}/video/'
        grant = self._post(path + 'initiate/', {'started_at': started_at, 'ended_at': ended_at})
        if grant['code'] == 'VIDEO_READY':
            return grant['data']['evidence_id']
        # Recover an earlier successful upload whose response was lost before
        # sending the same bytes again. Never overwrite an existing asset.
        try:
            return self._post(path + 'complete/')['data']['evidence_id']
        except VideoAPIError as exc:
            if exc.code != 'VIDEO_NOT_UPLOADED':
                raise
        data = grant['data']
        target = urlsplit(data['upload_url'])
        if target.scheme != 'https' or target.hostname != 'api.cloudinary.com':
            raise VideoAPIError('INVALID_UPLOAD_TARGET')
        if clip.stat().st_size > data['max_bytes']:
            raise VideoAPIError('INVALID_LOCAL_CLIP')
        try:
            with clip.open('rb') as source:
                response = requests.post(data['upload_url'], data=data['fields'],
                    files={'file': (clip.name, source, 'video/mp4')}, timeout=(5, 120),
                    allow_redirects=False)
        except requests.RequestException:
            # The upload might have succeeded: next attempt checks complete first.
            raise VideoAPIError('UPLOAD_NETWORK_ERROR', True) from None
        if response.status_code >= 500 or response.status_code == 429:
            raise VideoAPIError('UPLOAD_TEMPORARY_ERROR', True)
        if not response.ok and response.status_code != 409:
            # Retry verification once in case an existing asset caused the error.
            try:
                return self._post(path + 'complete/')['data']['evidence_id']
            except VideoAPIError as exc:
                if exc.code == 'VIDEO_NOT_UPLOADED':
                    raise VideoAPIError('UPLOAD_REJECTED') from None
                raise
        return self._post(path + 'complete/')['data']['evidence_id']
