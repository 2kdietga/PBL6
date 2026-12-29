from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.concurrency import revision
from accounts.models import DriverLicense, DriverProfile, FaceProfile, User


class RejectionReasonTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user('quantri', password='x', role='ADMIN')
        self.user = User.objects.create_user('taixe', password='x')
        today = timezone.localdate()
        self.driver = DriverProfile.objects.create(
            user=self.user, full_name='Tài xế', date_of_birth='1990-01-01', phone='0900000000', address='Đà Nẵng')
        self.license = DriverLicense.objects.create(
            driver=self.driver, license_number='1', license_class='C', issued_date=today - timedelta(days=9),
            expiry_date=today + timedelta(days=900), front_image_url='https://example.com/f.jpg',
            back_image_url='https://example.com/b.jpg')
        self.face = FaceProfile.objects.create(
            driver=self.driver, face_image_url='https://example.com/a.jpg', embedding=[0.1])
        self.client.force_login(self.admin)

    def act(self, action, target, **data):
        target.refresh_from_db()
        response = self.client.post(reverse('frontend:driver-action', args=[self.driver.pk]),
                                    {'action': action, 'version': revision(target), **data}, follow=True)
        for obj in (self.driver, self.license, self.face):
            obj.refresh_from_db()
        return response

    def test_every_rejection_requires_a_reason(self):
        for action, target, field in (('reject', self.driver, 'approval_status'),
                                      ('license-reject', self.license, 'status'),
                                      ('face-reject', self.face, 'approval_status')):
            for reason in ('', '  \r\n ', 'x' * 1001):
                with self.subTest(action=action, length=len(reason)):
                    self.act(action, target, reason=reason)
                    self.assertEqual(getattr(target, field), 'PENDING')
                    self.assertEqual(target.rejection_reason, '')

    def test_redo_requires_a_reason(self):
        for name, target, field, approved in (('license', self.license, 'status', 'ACTIVE'),
                                              ('face', self.face, 'approval_status', 'APPROVED')):
            with self.subTest(name=name):
                self.act(f'{name}-approve', target)
                self.act(f'{name}-redo', target)
                self.assertEqual(getattr(target, field), approved)
                self.act(f'{name}-redo', target, reason='Làm lại')
                self.assertEqual(getattr(target, field), 'REJECTED')
                self.assertEqual(target.rejection_reason, 'Làm lại')

    def test_driver_sees_escaped_reasons(self):
        self.act('license-reject', self.license, reason='Ảnh <b>mờ</b>')
        self.act('face-reject', self.face, reason='Che mặt')
        self.act('reject', self.driver, reason='Sai tên')
        self.assertEqual(self.driver.approval_status, 'REJECTED')
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse('frontend:license')), 'Ảnh &lt;b&gt;mờ&lt;/b&gt;')
        page = self.client.get(reverse('frontend:profile'))
        self.assertContains(page, 'Che mặt')
        self.assertContains(page, 'Sai tên')

    def test_approval_clears_reason(self):
        self.act('license-reject', self.license, reason='Ảnh mờ')
        self.license.status = 'PENDING'
        self.license.save()
        page = self.client.get(reverse('frontend:driver-detail', args=[self.driver.pk]) + '?tab=profile')
        self.assertContains(page, 'Lý do từ chối lần trước')
        self.act('license-approve', self.license)
        self.assertEqual((self.license.status, self.license.rejection_reason), ('ACTIVE', ''))

    def test_incomplete_profile_cannot_be_rejected(self):
        self.face.delete()
        self.face = self.license
        response = self.act('reject', self.driver, reason='Thiếu ảnh')
        self.assertContains(response, 'chưa thể từ chối')
        self.assertEqual(self.driver.rejection_reason, '')
        self.assertNotContains(response, 'value="reject"')
