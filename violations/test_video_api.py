from datetime import timedelta
from unittest.mock import patch

import cloudinary.api
from django.test import TestCase, override_settings

from accounts.models import User
from .models import Evidence, Violation, VideoUpload
from .test_device_api import VideoEventFixture


@override_settings(DEVICE_API_REQUIRE_HTTPS=False, CLOUDINARY={'cloud_name': 'test', 'api_key': 'key', 'api_secret': 'secret'})
class VideoTests(VideoEventFixture, TestCase):
    def test_private_playback_checks_driver_and_admin_scope(self):
        self.assertEqual(self.send(video=self.video(delivery_type='authenticated')).status_code, 201)
        self.assertEqual(self.lookup.call_args.kwargs['type'], 'authenticated')
        evidence = Evidence.objects.get()
        self.assertTrue(evidence.authenticated)
        self.assertEqual(self.client.get(evidence.safe_url).status_code, 302)
        self.client.force_login(self.user)
        self.assertContains(self.client.get(f'/violations/{evidence.violation_id}/'), evidence.safe_url)
        with patch('violations.video_api.cloudinary.utils.private_download_url', return_value='https://res.cloudinary.com/test/signed.mp4') as sign:
            self.assertEqual(self.client.get(evidence.safe_url).status_code, 302)
            self.assertEqual(sign.call_args.kwargs['type'], 'authenticated')
        self.client.force_login(User.objects.create_user('other'))
        self.assertEqual(self.client.get(evidence.safe_url).status_code, 404)
        self.client.force_login(User.objects.create_user('admin', role='ADMIN'))
        self.assertEqual(self.client.get(evidence.safe_url).status_code, 302)

    def test_public_playback_uses_verified_cloudinary_url(self):
        self.send()
        evidence = Evidence.objects.get()
        self.assertEqual(evidence.safe_url, self.asset()['secure_url'])
        self.client.force_login(self.user)
        self.assertContains(self.client.get(f'/violations/{evidence.violation_id}/'), evidence.safe_url)

    def test_no_upload_grant_or_complete_endpoints_remain(self):
        base = f"/api/v1/device/violations/{self.payload['event_id']}/video/"
        for suffix in ('initiate/', 'complete/'):
            self.assertEqual(self.client.post(base + suffix, {}, **self.headers).status_code, 404)

    def test_wrong_device_video_id_and_invalid_clip_time(self):
        for video, code in [
            (self.video(public_id='savelife/violation-videos/R02/another'), 'INVALID_VIDEO_ID'),
            (self.video(started_at='bad'), 'INVALID_CLIP_TIME'),
            (self.video(started_at=self.detected.isoformat(), ended_at=self.detected.isoformat()), 'INVALID_CLIP_TIME'),
            (self.video(started_at=(self.detected + timedelta(seconds=1)).isoformat()), 'INVALID_CLIP_TIME'),
            (self.video(delivery_type='private'), 'INVALID_PAYLOAD'),
            (self.video(url='https://evil.example/clip.mp4'), 'INVALID_PAYLOAD'),
        ]:
            self.assertEqual(self.send(video=video).json()['code'], code)
        self.lookup.assert_not_called()
        self.assertFalse(Violation.objects.exists())

    def test_reject_invalid_remote_asset_without_creating_event(self):
        self.lookup.side_effect = None
        for changes in ({'duration': float('nan')}, {'duration': 25}, {'bytes': 30 * 1024 * 1024},
                        {'format': 'avi'}, {'video': {'codec': 'hevc'}}, {'type': 'authenticated'},
                        {'resource_type': 'image'}, {'public_id': 'wrong'}, {'secure_url': 'http://example.com/clip.mp4'}):
            with self.subTest(changes=changes):
                self.lookup.return_value = {**self.asset(), **changes}
                self.assertEqual(self.send().json()['code'], 'VIDEO_REJECTED')
        self.assertFalse(Violation.objects.exists())
        self.assertFalse(Evidence.objects.exists())
        self.assertFalse(VideoUpload.objects.exists())

    def test_missing_remote_video_is_retryable(self):
        self.lookup.side_effect = cloudinary.api.NotFound('not uploaded')
        response = self.send()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['code'], 'VIDEO_NOT_UPLOADED')
        self.assertEqual(response.json()['retry_after_seconds'], 10)
        self.assertFalse(Violation.objects.exists())
