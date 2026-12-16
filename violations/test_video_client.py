from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import cloudinary.exceptions
from examples.raspberry_pi.video_client import VideoClient, VideoAPIError


class PiVideoClientTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clip = Path(self.temp.name) / 'clip.mp4'
        self.clip.write_bytes(b'mp4-placeholder')
        self.client = VideoClient('https://web.example.com', 'device-secret', 'R01',
            cloud_name='test', api_key='storage-key', api_secret='storage-secret')
        self.event = {'event_id': '55bd1ba8-2577-4b51-81ab-d90685ed8a34', 'session_id': 120,
            'violation_code': 'DROWSINESS', 'detected_at': '2026-11-29T08:00:05Z', 'confidence': 0.94}
        self.public_id = 'savelife/violation-videos/R01/' + self.event['event_id']
        self.response = Mock(ok=True, status_code=201)
        self.response.json.return_value = {'code': 'VIOLATION_RECORDED', 'data': {'evidence_id': 9}}

    def upload(self):
        return self.client.upload(self.event, self.clip, '2026-11-29T08:00:00Z', '2026-11-29T08:00:15Z')

    def test_direct_upload_before_one_json_notification_without_grant(self):
        order = []
        def upload(*args, **kwargs):
            order.append('cloudinary')
            self.assertEqual(kwargs['api_secret'], 'storage-secret')
            self.assertEqual(kwargs['public_id'], self.public_id)
            self.assertEqual(kwargs['resource_type'], 'video')
            self.assertFalse(kwargs['overwrite'])
            self.assertNotIn('headers', kwargs)
            return {'public_id': self.public_id}
        def notify(*args, **kwargs):
            order.append('django')
            self.assertEqual(args[0], 'https://web.example.com/api/v1/device/violations/')
            self.assertEqual(kwargs['headers']['Authorization'], 'Bearer device-secret')
            self.assertNotIn('api_secret', str(kwargs['json']))
            self.assertEqual(kwargs['json']['video']['public_id'], self.public_id)
            return self.response
        with patch('examples.raspberry_pi.video_client.cloudinary.uploader.upload', side_effect=upload), \
             patch('examples.raspberry_pi.video_client.requests.post', side_effect=notify):
            self.assertEqual(self.upload(), 9)
        self.assertEqual(order, ['cloudinary', 'django'])
        self.assertTrue(self.clip.exists())

    def test_retry_keeps_public_id_and_accepts_existing_asset(self):
        with patch('examples.raspberry_pi.video_client.cloudinary.uploader.upload', return_value={'existing': True}) as upload, \
             patch('examples.raspberry_pi.video_client.requests.post', return_value=self.response):
            self.assertEqual(self.upload(), 9)
            self.assertEqual(self.upload(), 9)
            self.assertEqual([call.kwargs['public_id'] for call in upload.call_args_list], [self.public_id] * 2)

    def test_report_retries_notification_without_uploading_file(self):
        with patch('examples.raspberry_pi.video_client.cloudinary.uploader.upload') as upload, \
             patch('examples.raspberry_pi.video_client.requests.post', return_value=self.response):
            self.assertEqual(self.client.report(self.event, '2026-11-29T08:00:00Z', '2026-11-29T08:00:15Z'), 9)
            upload.assert_not_called()

    def test_storage_failure_does_not_notify_or_delete_clip(self):
        with patch('examples.raspberry_pi.video_client.cloudinary.uploader.upload', side_effect=cloudinary.exceptions.Error('offline')), \
             patch('examples.raspberry_pi.video_client.requests.post') as post:
            with self.assertRaises(VideoAPIError) as result:
                self.upload()
            self.assertTrue(result.exception.retryable)
            post.assert_not_called()
        self.assertTrue(self.clip.exists())

    def test_failed_notification_keeps_clip_for_retry(self):
        self.response.ok = False
        self.response.status_code = 503
        self.response.json.return_value = {'code': 'STORAGE_UNAVAILABLE', 'retry_after_seconds': 10}
        with patch('examples.raspberry_pi.video_client.cloudinary.uploader.upload', return_value={'public_id': self.public_id}), \
             patch('examples.raspberry_pi.video_client.requests.post', return_value=self.response):
            with self.assertRaises(VideoAPIError) as result:
                self.upload()
            self.assertTrue(result.exception.retryable)
            self.assertEqual(result.exception.retry_after, 10)
        self.assertTrue(self.clip.exists())
