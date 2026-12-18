from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.concurrency import revision
from accounts.models import DriverProfile, User
from vehicles.models import DriverVehicleAssignment, Vehicle, VehicleType
from violations.models import Violation, ViolationType
from .models import DrivingSession, DrivingShift


class AdminManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user('operations-admin', role='ADMIN')
        cls.tech = User.objects.create_user('operations-tech', role='TECHNICIAN')
        cls.day = timezone.make_aware(datetime(2026, 12, 17, 8))
        cls.drivers = []
        kind = VehicleType.objects.create(name='Truck', category='TRUCK')
        cls.vehicle = Vehicle.objects.create(license_plate='43C-OPS01', vehicle_type=kind)
        cls.assignments = []
        for i in range(2):
            user = User.objects.create_user(f'operations-driver-{i}')
            driver = DriverProfile.objects.create(user=user, full_name=f'Tài xế {i}', date_of_birth=date(1990, 1, 1), phone='0900000000', address='Đà Nẵng')
            cls.drivers.append(driver)
            cls.assignments.append(DriverVehicleAssignment.objects.create(driver=driver, vehicle=cls.vehicle, start_at=cls.day-timedelta(days=1)))
        cls.shift = DrivingShift.objects.create(assignment=cls.assignments[0], second_assignment=cls.assignments[1], start_at=cls.day, end_at=cls.day+timedelta(hours=4))
        cls.empty_shift = DrivingShift.objects.create(assignment=cls.assignments[0], start_at=cls.day+timedelta(days=1), end_at=cls.day+timedelta(days=1, hours=4))
        cls.sessions = []
        for i, assignment in enumerate(cls.assignments):
            cls.sessions.append(DrivingSession.objects.create(assignment=assignment, shift=cls.shift,
                started_at=cls.day+timedelta(hours=i), ended_at=cls.day+timedelta(hours=i+1), status='ENDED'))
        # Same time/vehicle as scheduled shift, deliberately no shift FK.
        cls.orphan = DrivingSession.objects.create(assignment=cls.assignments[0], started_at=cls.day, ended_at=cls.day+timedelta(minutes=30), status='ENDED')
        cls.kind = ViolationType.objects.create(code='PHONE', name='Dùng điện thoại')
        cls.pending = []
        for i, session in enumerate([cls.sessions[0], cls.sessions[0], cls.sessions[1]]):
            cls.pending.append(Violation.objects.create(session=session, violation_type=cls.kind, severity='HIGH' if i < 2 else 'LOW', detected_at=cls.day+timedelta(minutes=5+i)))
        cls.approved = Violation.objects.create(session=cls.sessions[0], violation_type=cls.kind, severity='LOW', status='APPROVED', detected_at=cls.day+timedelta(minutes=10))
        cls.orphan_violation = Violation.objects.create(session=cls.orphan, violation_type=cls.kind, severity='HIGH', detected_at=cls.day+timedelta(minutes=20))

    def setUp(self):
        self.client.force_login(self.admin)

    def get(self, name, params=None, *args):
        return self.client.get(reverse('frontend:' + name, args=args), params or {})

    def test_violation_groups_combine_two_drivers_and_keep_orphan_separate(self):
        response = self.get('violations')
        groups = response.context['groups']
        self.assertEqual(len(groups), 2)
        group = groups[0]
        self.assertEqual(group['group_shift'], self.shift.pk)
        self.assertEqual((group['total'], group['pending'], group['approved'], group['high_pending']), (4, 3, 1, 2))
        self.assertIn('Tài xế 0', group['drivers'])
        self.assertIn('Tài xế 1', group['drivers'])
        self.assertEqual(groups[1]['group_session'], self.orphan.pk)
        self.assertContains(response, 'Chưa gắn ca')
        self.assertEqual(response.context['stats']['pending'], 4)

    def test_default_pending_and_explicit_all_or_approved(self):
        Violation.objects.filter(pk__in=[vp.pk for vp in self.pending]).update(status='REJECTED')
        self.assertEqual(len(self.get('violations').context['groups']), 1)
        self.assertEqual(len(self.get('violations', {'status': 'all'}).context['groups']), 2)
        groups = self.get('violations', {'status': 'APPROVED'}).context['groups']
        self.assertEqual([group['group_shift'] for group in groups], [self.shift.pk])

    def test_drill_down_is_scoped_to_exact_shift_and_actual_driver(self):
        groups = self.get('violations').context['groups']
        response = self.client.get(groups[0]['url'])
        self.assertTrue(response.context['is_events'])
        self.assertEqual({item['violation'].pk for item in response.context['events']}, {vp.pk for vp in self.pending})
        response = self.get('violations', {'shift': self.shift.pk, 'status': 'all', 'driver': self.drivers[1].pk})
        self.assertEqual([item['violation'].session_id for item in response.context['events']], [self.sessions[1].pk])
        self.assertEqual(response.context['stats']['total'], 1)

    def test_event_filters_include_date_type_severity_and_vehicle(self):
        response = self.get('violations', {'view': 'events', 'date_from': '2026-12-17', 'date_to': '2026-12-17',
            'severity': 'HIGH', 'violation_type': self.kind.pk, 'vehicle': self.vehicle.pk})
        self.assertEqual(len(response.context['events']), 3)
        self.assertEqual(self.get('violations', {'date_from': '2026-12-18'}).context['groups'], [])
        response = self.get('violations', {'date_from': '2026-12-18', 'date_to': '2026-12-17'})
        self.assertTrue(response.context['filters'].errors)
        self.assertEqual(response.context['groups'], [])

    def test_invalid_scope_and_state_do_not_expose_unfiltered_rows(self):
        for params in ({'shift': 'bad'}, {'status': 'bad'}, {'session': '-1'}, {'date_to': 'wrong'}):
            response = self.get('violations', params)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['pagination'].paginator.count, 0)

    def test_pagination_counts_groups_independently_of_events(self):
        for i in range(21):
            Violation.objects.create(session=self.sessions[0], violation_type=self.kind, severity='LOW', detected_at=self.day)
        self.assertEqual(self.get('violations').context['pagination'].paginator.count, 2)
        response = self.get('violations', {'view': 'events', 'page': 2, 'q': 'PHONE', 'status': 'PENDING'})
        self.assertEqual(response.context['pagination'].number, 2)
        self.assertEqual(len(response.context['events']), 5)
        self.assertIn('q=PHONE', response.context['pagination_query'])
        self.assertIn('status=PENDING', response.context['pagination_query'])

    def test_session_groups_count_distinct_sessions_with_many_violations(self):
        response = self.get('sessions')
        groups = response.context['groups']
        shared = next(group for group in groups if group['group_shift'] == self.shift.pk)
        self.assertEqual((shared['session_count'], shared['pending'], shared['approved']), (2, 3, 1))
        self.assertEqual(len(groups), 2)
        self.assertEqual(response.context['stats'], {'total': 3, 'active': 0, 'unassigned': 1})
        self.assertNotIn(self.empty_shift.pk, [group['group_shift'] for group in groups])
        response = self.client.get(shared['url'])
        self.assertEqual({session.pk for session in response.context['sessions']}, {session.pk for session in self.sessions})

    def test_shift_detail_links_sessions_and_violation_queue(self):
        response = self.get('shift-detail', None, self.shift.pk)
        self.assertEqual(response.context['violation_stats']['pending'], 3)
        self.assertEqual(len(response.context['management_sessions']), 2)
        self.assertContains(response, reverse('frontend:session-detail', args=[self.sessions[0].pk]))
        self.assertContains(response, 'Vi phạm toàn ca')

    def test_session_quick_filters_keep_orphans_visible_and_filter_status(self):
        response = self.get('sessions')
        orphans = self.client.get(response.context['unassigned_url'])
        self.assertEqual([group['group_session'] for group in orphans.context['groups']], [self.orphan.pk])
        active = self.client.get(response.context['active_url'])
        self.assertEqual(active.context['pagination'].paginator.count, 0)

    def test_session_detail_is_individual_and_never_merges_orphans(self):
        response = self.get('session-detail', None, self.sessions[1].pk)
        self.assertEqual(response.context['stats']['total'], 1)
        self.assertContains(response, 'Tài xế 1')
        self.assertNotContains(response, 'Tài xế 0')
        response = self.get('session-detail', None, self.orphan.pk)
        self.assertContains(response, 'Phiên chưa gắn ca')
        self.assertEqual(response.context['stats']['total'], 1)

    def test_review_next_and_back_preserve_filters_and_scope(self):
        back = f'/violations/?view=events&shift={self.shift.pk}&status=PENDING&severity=HIGH'
        vp = self.pending[0]
        response = self.get('violation-detail', {'back': back}, vp.pk)
        self.assertEqual(response.context['review_back'], back)
        next_url = response.context['next_pending_url']
        self.assertIn(f'/violations/{self.pending[1].pk}/', next_url)
        self.assertEqual(parse_qs(urlsplit(next_url).query)['back'], [back])
        response = self.client.post(reverse('frontend:violation-review', args=[vp.pk]), {
            'version': revision(vp), 'action': 'reject', 'violation_type': self.kind.pk, 'severity': 'HIGH', 'admin_note': 'False positive', 'back': back})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(parse_qs(urlsplit(response.url).query)['back'], [back])
        vp.refresh_from_db()
        self.assertEqual(vp.status, 'REJECTED')

    def test_external_and_malformed_back_urls_are_ignored(self):
        for back in ('https://evil.example/violations/', '//evil.example/violations/', '/profile/', 'http://['):
            response = self.get('violation-detail', {'back': back}, self.pending[0].pk)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['review_back'].startswith('/violations/?'))

    def test_driver_and_technician_cannot_access_admin_session_detail(self):
        for user in (self.drivers[0].user, self.tech):
            self.client.force_login(user)
            self.assertEqual(self.get('session-detail', None, self.sessions[0].pk).status_code, 403)
        self.client.force_login(self.drivers[1].user)
        response = self.get('violations')
        self.assertNotContains(response, f'VP-{self.orphan_violation.pk}')
        self.assertNotContains(response, 'GIÁM SÁT & XỬ LÝ')

    def test_group_label_queries_do_not_grow_per_group(self):
        with CaptureQueriesContext(connection) as before:
            self.get('violations')
        for i in range(12):
            session = DrivingSession.objects.create(assignment=self.assignments[0], started_at=self.day,
                ended_at=self.day+timedelta(minutes=30), status='ENDED')
            Violation.objects.create(session=session, violation_type=self.kind, severity='LOW', detected_at=self.day)
        with CaptureQueriesContext(connection) as after:
            response = self.get('violations')
        self.assertEqual(len(response.context['groups']), 14)
        self.assertEqual(len(before), len(after))
