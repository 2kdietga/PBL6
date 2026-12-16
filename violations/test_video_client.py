from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from examples.raspberry_pi.video_client import VideoClient, VideoAPIError


class PiVideoClientTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.clip = Path(self.temp.name) / 'clip.mp4'
        self.clip.write_bytes(b'mp4-placeholder')
        self.client = VideoClient('https://web.example.com', 'device-secret')
        self.event = '55bd1ba8-2577-4b51-81ab-d90685ed8a34'
        self.grant = {'code': 'VIDEO_UPLOAD_GRANTED', 'data': {
            'upload_url': 'https://api.cloudinary.com/v1_1/test/video/upload',
            'max_bytes': 20971520, 'fields': {'signature': 'signed'}}}

    def upload(self):
        return self.client.upload(self.event, self.clip, '2026-11-29T08:00:00Z', '2026-11-29T08:00:15Z')

    def test_recover_existing_upload_without_sending_bytes(self):
        with patch.object(self.client, '_post', side_effect=[self.grant, {'data': {'evidence_id': 9}}]), patch('examples.raspberry_pi.video_client.requests.post') as post:
            self.assertEqual(self.upload(), 9)
            post.assert_not_called()
        self.assertTrue(self.clip.exists())

    def test_upload_does_not_send_device_authorization_to_storage(self):
        response = Mock(ok=True, status_code=200)
        with patch.object(self.client, '_post', side_effect=[self.grant, VideoAPIError('VIDEO_NOT_UPLOADED', True), {'data': {'evidence_id': 9}}]), patch('examples.raspberry_pi.video_client.requests.post', return_value=response) as post:
            self.assertEqual(self.upload(), 9)
            self.assertNotIn('headers', post.call_args.kwargs)
            self.assertFalse(post.call_args.kwargs['allow_redirects'])
        self.assertTrue(self.clip.exists())
