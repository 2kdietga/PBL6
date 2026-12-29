from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.concurrency import revision
from accounts.models import DriverProfile, User
from driving.models import DrivingSession
from vehicles.models import DriverVehicleAssignment, Vehicle, VehicleType
from violations.models import Evidence, Violation, ViolationType


class ReviewFlowTests(TestCase):
    def setUp(self):
        now = timezone.now()
        self.client.force_login(User.objects.create_user('quantri', password='x', role='ADMIN'))
        driver = DriverProfile.objects.create(user=User.objects.create_user('taixe', password='x'), full_name='Tài xế',
                                              date_of_birth='1990-01-01', phone='0900000000', address='Đà Nẵng')
        vehicle = Vehicle.objects.create(
            vehicle_type=VehicleType.objects.create(name='Xe tải thử', category='TRUCK'), license_plate='43C-1',
            brand='H', model='H', manufacture_year=2021, load_capacity=8000, gross_vehicle_weight=12000)
        assignment = DriverVehicleAssignment.objects.create(driver=driver, vehicle=vehicle, start_at=now - timedelta(days=2))
        session = DrivingSession.objects.create(assignment=assignment, vehicle=vehicle, status='ENDED',
                                                started_at=now - timedelta(hours=9), ended_at=now)
        kind = ViolationType.objects.first() or ViolationType.objects.create(code='T', name='T')
        # Newest first is the review order.
        self.items = [Violation.objects.create(session=session, violation_type=kind, severity=kind.default_severity,
                                               detected_at=now - timedelta(hours=n)) for n in (1, 2, 3)]
        for item in self.items:
            Evidence.objects.create(violation=item, type='VIDEO', url='https://example.com/v.mp4',
                                    captured_at=item.detected_at)
        self.back = reverse('frontend:violations') + '?view=events'

    def path(self, item, name='violation-detail'):
        return reverse(f'frontend:{name}', args=[item.pk])

    def review(self, item, action):
        item.refresh_from_db()
        response = self.client.post(self.path(item, 'violation-review'), {
            'action': action, 'version': revision(item), 'back': self.back,
            'violation_type': item.violation_type_id, 'admin_note': ''})
        item.refresh_from_db()
        return response

    def test_decisions_advance_and_finish_at_the_list(self):
        first, second, third = self.items
        response = self.review(first, 'approve')
        self.assertEqual(first.status, 'APPROVED')
        self.assertTrue(response.url.startswith(self.path(second) + '?'))
        page = self.client.get(response.url)
        self.assertContains(page, f'Mở lại VP-{first.pk}')
        self.assertTrue(self.review(second, 'reject').url.startswith(self.path(third) + '?'))
        self.assertEqual(second.status, 'REJECTED')
        self.assertEqual(self.review(third, 'approve').url, self.back)

    def test_skipping_visits_every_pending_record(self):
        seen, item = [], self.items[0]
        for _ in self.items:
            seen.append(item.pk)
            url = self.client.get(self.path(item), {'back': self.back}).context['next_pending_url']
            item = next(row for row in self.items if url.startswith(self.path(row) + '?'))
        self.assertEqual(seen, [row.pk for row in self.items])
        self.assertEqual(item, self.items[0])

    def test_reopen_stays_on_the_record(self):
        first = self.items[0]
        self.review(first, 'reject')
        self.assertTrue(self.review(first, 'reopen').url.startswith(self.path(first)))
        self.assertEqual(first.status, 'PENDING')

    def test_missing_video_blocks_only_approval(self):
        first = self.items[0]
        first.evidences.all().delete()
        self.assertContains(self.client.get(self.path(first)), 'value="approve" disabled')
        self.review(first, 'approve')
        self.assertEqual(first.status, 'PENDING')
        self.review(first, 'reject')
        self.assertEqual(first.status, 'REJECTED')
