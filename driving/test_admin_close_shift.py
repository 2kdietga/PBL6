from datetime import timedelta

from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.concurrency import revision
from accounts.models import User
from . import test_session_api as fixtures
from .admin_shift_services import close_shift
from .models import DrivingSession, DrivingTrip, ShiftAudit
from .shift_services import attendance, delete_shift, monthly_summary, shift_action


@override_settings(FACE_COSINE_THRESHOLD='0.75', FACE_COSINE_MARGIN=0.05, DEVICE_API_REQUIRE_HTTPS=False)
class AdminCloseShiftTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.SessionAPITests.setUpTestData.__func__(cls)
        cls.admin = User.objects.create_user('close-shift-admin', role='ADMIN')
        cls.tech = User.objects.create_user('close-shift-tech', role='TECHNICIAN')

    def setUp(self):
        fixtures.SessionAPITests.setUp(self)
        self.client.force_login(self.admin)
        self.close_url = reverse('frontend:shift-close', args=[self.shift.pk])
        self.detail_url = reverse('frontend:shift-detail', args=[self.shift.pk])

    def start(self):
        return fixtures.SessionAPITests.start(self)

    def close(self, **extra):
        return self.client.post(self.close_url, {'version': revision(self.shift), 'reason': 'Pi disconnected after handover', **extra})

    def test_running_session_disables_button_and_backend_rejects_forged_post(self):
        self.start()
        response = self.client.get(self.detail_url)
        self.assertFalse(response.context['can_close'])
        self.assertContains(response, 'disabled>Kết thúc ca</button>')
        self.assertRedirects(self.close(), self.detail_url)
        self.shift.refresh_from_db()
        self.assertIsNone(self.shift.closed_at)
        self.assertEqual(DrivingTrip.objects.get().status, 'ACTIVE')
        self.assertEqual(DrivingSession.objects.get().status, 'STARTED')
        self.assertFalse(ShiftAudit.objects.filter(action='Kết thúc ca').exists())

    def test_paused_trip_closes_without_changing_ended_session(self):
        started = self.start().json()['data']
        fixtures.SessionAPITests.end(self, started['session_id'])
        session = DrivingSession.objects.get()
        original = (session.ended_at, session.end_reason)
        self.assertTrue(self.client.get(self.detail_url).context['can_close'])
        self.assertRedirects(self.close(), self.detail_url)
        self.shift.refresh_from_db()
        trip = DrivingTrip.objects.get()
        self.assertEqual(trip.status, 'COMPLETED')
        self.assertEqual(trip.completed_at, self.shift.closed_at)
        self.assertEqual(self.shift.closed_by, self.admin)
        session.refresh_from_db()
        self.assertEqual((session.ended_at, session.end_reason), original)
        context = self.client.get(self.context_url, **self.headers).json()['data']
        self.assertIsNone(context['active_trip'])
        self.assertIsNone(context['active_session'])
        self.assertEqual(self.start().json()['code'], 'NO_SCHEDULED_SHIFT')

    def test_ca_without_sessions_closes_without_fabricating_a_trip(self):
        self.assertRedirects(self.close(), self.detail_url)
        self.shift.refresh_from_db()
        self.assertIsNotNone(self.shift.closed_at)
        self.assertFalse(DrivingTrip.objects.exists())
        self.assertFalse(DrivingSession.objects.exists())
        self.assertTrue(attendance(self.shift)['completed'])
        self.assertEqual(self.start().json()['code'], 'NO_SCHEDULED_SHIFT')
        with self.assertRaisesMessage(ValidationError, 'không thể mở thêm phiên'):
            DrivingSession.objects.create(assignment=self.assignment, shift=self.shift, started_at=timezone.now())

    def test_legacy_ended_sessions_can_close_without_inventing_trip_history(self):
        session = DrivingSession.objects.create(assignment=self.assignment, shift=self.shift,
            started_at=timezone.now()-timedelta(minutes=10), ended_at=timezone.now()-timedelta(minutes=5), status='ENDED')
        self.assertRedirects(self.close(), self.detail_url)
        session.refresh_from_db()
        self.assertIsNone(session.trip_id)
        self.assertFalse(DrivingTrip.objects.exists())
        self.assertEqual(session.status, 'ENDED')

    def test_session_started_after_page_load_is_rechecked_under_lock(self):
        detail = self.client.get(self.detail_url)
        self.assertTrue(detail.context['can_close'])
        version = detail.context['version']
        self.start()
        response = self.close(version=version)
        self.assertRedirects(response, self.detail_url)
        self.shift.refresh_from_db()
        self.assertIsNone(self.shift.closed_at)

    def test_second_driver_running_also_blocks_close(self):
        relief, assignment = fixtures.SessionAPITests.add_second_driver(self)
        self.shift.refresh_from_db()
        self.extract.return_value = relief.face_profile.embedding
        self.start()
        self.assertRedirects(self.close(), self.detail_url)
        self.shift.refresh_from_db()
        self.assertIsNone(self.shift.closed_at)

    def test_close_records_actor_reason_and_before_after(self):
        self.close()
        log = ShiftAudit.objects.get(action='Kết thúc ca')
        self.assertEqual(log.actor, self.admin)
        self.assertEqual(log.actor_name, self.admin.username)
        self.assertEqual(log.reason, 'Pi disconnected after handover')
        self.assertIsNone(log.before['closed_at'])
        self.assertIsNotNone(log.after['closed_at'])
        self.assertEqual(log.after['closed_by_id'], self.admin.pk)
        response = self.client.get(self.detail_url)
        self.assertContains(response, self.admin.username)
        self.assertContains(response, log.reason)

    def test_blank_reason_or_stale_revision_has_no_effect(self):
        for data in ({'reason': ''}, {'reason': ' '}, {'reason': 'x'*2001}, {'version': 'stale'}, {'version': ''}):
            self.close(**data)
            self.shift.refresh_from_db()
            self.assertIsNone(self.shift.closed_at)
        self.assertFalse(ShiftAudit.objects.filter(action='Kết thúc ca').exists())

    def test_repeat_submit_does_not_change_time_or_duplicate_audit(self):
        version = revision(self.shift)
        self.close(version=version)
        self.shift.refresh_from_db()
        closed_at = self.shift.closed_at
        self.close(version=version)
        self.close(version=revision(self.shift))
        self.shift.refresh_from_db()
        self.assertEqual(self.shift.closed_at, closed_at)
        self.assertEqual(ShiftAudit.objects.filter(action='Kết thúc ca').count(), 1)

    def test_cancelled_or_device_completed_trip_cannot_be_closed_again(self):
        self.shift.cancelled = True
        self.shift.save()
        self.close()
        self.shift.refresh_from_db()
        self.assertIsNone(self.shift.closed_at)
        self.shift.cancelled = False
        self.shift.save()
        started = self.start().json()['data']
        self.client.post(reverse('device-api:trip-event'), {'event': 'TRIP_COMPLETED',
            'trip_id': started['trip_id'], 'session_id': started['session_id']}, content_type='application/json', **self.headers)
        self.close()
        self.shift.refresh_from_db()
        self.assertIsNone(self.shift.closed_at)

    def test_only_admin_post_with_csrf_can_close(self):
        for user in (self.user, self.tech):
            self.client.force_login(user)
            self.assertEqual(self.close().status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.close_url).status_code, 405)
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.admin)
        self.assertEqual(secure.post(self.close_url, {'version': revision(self.shift), 'reason': 'End'}).status_code, 403)
        self.shift.refresh_from_db()
        self.assertIsNone(self.shift.closed_at)

    def test_closed_unused_shift_keeps_history_and_cannot_be_cancelled_or_deleted(self):
        self.close()
        self.shift.refresh_from_db()
        response = self.client.get(self.detail_url)
        self.assertFalse(response.context['can_delete'])
        self.assertFalse(response.context['can_correct'])
        self.assertFalse(response.context['can_edit'])
        with self.assertRaises(ValidationError):
            delete_shift(self.shift.pk, revision(self.shift), self.admin)
        with self.assertRaises(ValidationError):
            shift_action(self.shift.pk, {'version': revision(self.shift), 'action': 'cancel', 'response': 'Cancel'}, self.admin)
        with self.assertRaises(ValidationError):
            shift_action(self.shift.pk, {'version': revision(self.shift), 'action': 'acknowledge'}, self.user)

    def test_closed_before_estimate_is_counted_as_finished_in_report(self):
        self.close()
        summary = monthly_summary(self.driver, timezone.localdate(self.shift.start_at))
        self.assertEqual(summary['due'], 1)
        self.assertEqual(summary['pending'], 1)
