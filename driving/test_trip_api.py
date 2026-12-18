import importlib
import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from vehicles.models import Device
from . import test_session_api as fixtures
from .models import DrivingSession, DrivingShift, DrivingTrip, TripEvent
from .shift_forms import ShiftForm
from .shift_services import attendance, monthly_summary


@override_settings(FACE_COSINE_THRESHOLD='0.75', FACE_COSINE_MARGIN=0.05, DEVICE_API_REQUIRE_HTTPS=False)
class TripAPITests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.SessionAPITests.setUpTestData.__func__(cls)
        cls.admin = User.objects.create_user('trip-admin', role='ADMIN')

    def setUp(self):
        fixtures.SessionAPITests.setUp(self)
        self.event_url = reverse('device-api:trip-event')

    def start(self):
        return fixtures.SessionAPITests.start(self)

    def end(self, pk):
        return fixtures.SessionAPITests.end(self, pk)

    def event(self, data, **extra):
        return self.client.post(self.event_url, json.dumps(data), content_type='application/json', **(extra or self.headers))

    def payload(self, started, name='DRIVER_SWITCHED', **extra):
        return {'event': name, 'device_code': self.device.device_code, 'trip_id': started['trip_id'],
                'session_id': started['session_id'], 'reason': 'button_pressed', **extra}

    def context(self):
        return self.client.get(self.context_url, **self.headers).json()['data']

    def test_first_face_start_creates_trip_and_context(self):
        started = self.start().json()['data']
        self.assertIsNotNone(started['trip_id'])
        self.assertEqual(started['trip']['status'], 'ACTIVE')
        self.assertEqual(started['trip']['shift_id'], self.shift.pk)
        self.assertEqual(self.context()['active_trip']['trip_id'], started['trip_id'])
        self.assertEqual(TripEvent.objects.get().event, 'SESSION_STARTED')

    def test_switch_keeps_trip_and_next_verified_driver_gets_new_session(self):
        relief, assignment = fixtures.SessionAPITests.add_second_driver(self)
        first = self.start().json()['data']
        response = self.event(self.payload(first))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()['data']['trip']['status'], 'ACTIVE')
        self.assertTrue(response.json()['data']['trip']['waiting_for_driver'])
        self.assertIsNone(self.context()['active_session'])
        self.assertEqual(self.context()['active_trip']['trip_id'], first['trip_id'])
        self.extract.return_value = relief.face_profile.embedding
        second = self.start().json()['data']
        self.assertEqual(second['trip_id'], first['trip_id'])
        self.assertNotEqual(second['session_id'], first['session_id'])
        self.assertEqual(second['driver']['id'], relief.pk)
        self.assertEqual(DrivingTrip.objects.count(), 1)
        self.assertEqual(DrivingSession.objects.get(pk=first['session_id']).end_reason, 'DRIVER_SWITCHED')

    def test_session_end_old_and_new_endpoints_do_not_complete_trip(self):
        started = self.start().json()['data']
        self.assertEqual(self.end(started['session_id']).status_code, 200)
        self.assertEqual(self.context()['active_trip']['status'], 'ACTIVE')
        second = self.start().json()['data']
        response = self.event(self.payload(second, 'SESSION_ENDED'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(DrivingTrip.objects.get().status, 'ACTIVE')

    def test_complete_trip_closes_current_session_and_records_actual_end(self):
        started = self.start().json()['data']
        response = self.event(self.payload(started, 'TRIP_COMPLETED', reason='end_button_confirmed'))
        self.assertEqual(response.status_code, 200, response.content)
        trip = DrivingTrip.objects.get()
        session = DrivingSession.objects.get()
        self.assertEqual(trip.status, 'COMPLETED')
        self.assertEqual(session.status, 'ENDED')
        self.assertEqual(session.end_reason, 'TRIP_COMPLETED')
        self.assertGreaterEqual(trip.completed_at, session.ended_at)
        self.assertLess(trip.completed_at, self.shift.end_at)  # Actual completion can be early.
        self.assertIsNone(self.context()['active_session'])
        self.assertIsNone(self.context()['active_trip'])
        self.assertTrue(attendance(DrivingShift.objects.get(pk=self.shift.pk))['can_review'])

    def test_complete_while_waiting_for_next_driver(self):
        started = self.start().json()['data']
        self.event(self.payload(started))
        self.assertEqual(self.event(self.payload(started, 'TRIP_COMPLETED')).status_code, 200)
        self.assertEqual(DrivingTrip.objects.get().status, 'COMPLETED')

    def test_passed_estimate_never_closes_trip_and_driver_can_resume(self):
        relief, assignment = fixtures.SessionAPITests.add_second_driver(self)
        started = self.start().json()['data']
        self.event(self.payload(started))
        DrivingShift.objects.filter(pk=self.shift.pk).update(end_at=timezone.now()-timedelta(minutes=1))
        shift = DrivingShift.objects.get(pk=self.shift.pk)
        actual = attendance(shift)
        self.assertTrue(actual['trip_active'])
        self.assertFalse(actual['can_review'])
        self.assertIn('quá giờ dự kiến', actual['activity'])
        self.extract.return_value = relief.face_profile.embedding
        resumed = self.start()
        self.assertEqual(resumed.status_code, 201, resumed.content)
        self.assertEqual(resumed.json()['data']['trip_id'], started['trip_id'])

    def test_first_start_after_estimate_still_allowed_for_latest_shift(self):
        DrivingShift.objects.filter(pk=self.shift.pk).update(end_at=timezone.now()-timedelta(minutes=1))
        self.assertEqual(self.start().status_code, 201)

    def test_stale_completion_cannot_close_new_driver_session(self):
        first = self.start().json()['data']
        self.event(self.payload(first))
        second = self.start().json()['data']
        response = self.event(self.payload(first, 'TRIP_COMPLETED'))
        self.assertEqual(response.json()['code'], 'STALE_TRIP_SESSION')
        self.assertEqual(DrivingSession.objects.get(pk=second['session_id']).status, 'STARTED')
        self.assertEqual(DrivingTrip.objects.get().status, 'ACTIVE')
        self.assertEqual(self.event(self.payload(first)).status_code, 200)
        self.assertEqual(DrivingSession.objects.get(pk=second['session_id']).status, 'STARTED')

    def test_event_id_retry_has_one_transition_and_conflicting_reuse_rejected(self):
        started = self.start().json()['data']
        payload = self.payload(started, event_id=str(uuid4()))
        first = self.event(payload).json()['data']
        second = self.event(payload).json()['data']
        self.assertEqual(first, second)
        self.assertEqual(TripEvent.objects.filter(event='DRIVER_SWITCHED').count(), 1)
        self.assertEqual(self.event({**payload, 'event': 'TRIP_COMPLETED'}).json()['code'], 'EVENT_ID_CONFLICT')

    def test_complete_retry_is_idempotent_and_completed_shift_cannot_restart(self):
        started = self.start().json()['data']
        payload = self.payload(started, 'TRIP_COMPLETED')
        first = self.event(payload).json()['data']
        second = self.event(payload).json()['data']
        self.assertEqual(first['trip']['completed_at'], second['trip']['completed_at'])
        self.assertFalse(second['changed'])
        self.assertEqual(self.start().json()['code'], 'NO_SCHEDULED_SHIFT')
        self.assertEqual(self.event(self.payload(started)).json()['code'], 'TRIP_ALREADY_COMPLETED')

    def test_completed_trip_retry_does_not_close_next_shift_trip(self):
        started = self.start().json()['data']
        payload = self.payload(started, 'TRIP_COMPLETED')
        self.event(payload)
        DrivingShift.objects.create(assignment=self.assignment, start_at=timezone.now()-timedelta(minutes=1), end_at=timezone.now()+timedelta(hours=1))
        next_started = self.start().json()['data']
        self.assertNotEqual(started['trip_id'], next_started['trip_id'])
        self.assertEqual(self.event(payload).status_code, 200)
        self.assertEqual(self.context()['active_session']['session_id'], next_started['session_id'])

    def test_other_device_and_invalid_session_cannot_change_trip(self):
        started = self.start().json()['data']
        self.assertEqual(self.event(self.payload(started, device_code=self.other_device.device_code), HTTP_AUTHORIZATION='Bearer other').status_code, 404)
        self.assertEqual(self.event(self.payload(started, session_id=999999)).status_code, 404)
        self.assertEqual(self.event(self.payload(started, device_code='wrong')).status_code, 403)
        self.assertEqual(DrivingTrip.objects.get().status, 'ACTIVE')

    def test_complete_still_works_when_vehicle_or_driver_is_suspended(self):
        started = self.start().json()['data']
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        Device.objects.filter(pk=self.device.pk).update(status='MAINTENANCE')
        self.assertEqual(self.event(self.payload(started, 'TRIP_COMPLETED')).status_code, 200)

    def test_invalid_payloads_and_json_start_do_not_create_or_close_sessions(self):
        started = self.start().json()['data']
        for extra in ({'session_id': True}, {'trip_id': 'trip-001'}, {'event_id': 'bad'}, {'reason': 'x'*201}, {'event': []}):
            self.assertEqual(self.event(self.payload(started, **extra)).status_code, 400)
        self.assertEqual(self.event(self.payload(started, 'SESSION_STARTED')).json()['code'], 'FACE_VERIFICATION_REQUIRED')
        self.assertEqual(DrivingSession.objects.get().status, 'STARTED')

    def test_open_trip_cannot_be_moved_or_corrected_between_drivers(self):
        started = self.start().json()['data']
        self.event(self.payload(started))
        device = Device.objects.get(pk=self.device.pk)
        device.vehicle = self.other_vehicle
        with self.assertRaises(ValidationError):
            device.save()
        self.client.force_login(self.admin)
        detail = self.client.get(reverse('frontend:shift-detail', args=[self.shift.pk]))
        self.assertFalse(detail.context['can_correct'])
        self.assertContains(detail, 'Chờ tài xế tiếp theo')
        self.assertContains(detail, 'Dự kiến kết thúc')

    def test_open_trip_is_visible_on_calendar_even_outside_selected_week(self):
        self.start()
        self.client.force_login(self.admin)
        response = self.client.get(reverse('frontend:shifts'), {'week': (timezone.localdate()+timedelta(days=30)).isoformat()})
        self.assertEqual(len(response.context['ongoing']), 1)
        self.assertContains(response, 'Chuyến đang mở')

    def test_month_report_does_not_classify_open_overdue_trip_as_finished(self):
        self.start()
        DrivingShift.objects.filter(pk=self.shift.pk).update(end_at=timezone.now()-timedelta(minutes=1))
        summary = monthly_summary(self.driver, timezone.localdate())
        self.assertEqual(summary['total'], 1)
        self.assertEqual(summary['due'], 0)
        self.assertEqual(summary['pending'], 0)

    def test_form_labels_estimated_end_and_history_is_not_fabricated(self):
        self.assertEqual(ShiftForm().fields['end_at'].label, 'Dự kiến kết thúc')
        older = DrivingSession.objects.create(assignment=self.assignment, shift=self.shift, source_device=self.device,
            started_at=timezone.now()-timedelta(minutes=20), ended_at=timezone.now()-timedelta(minutes=10), status='ENDED')
        open_session = DrivingSession.objects.create(assignment=self.assignment, shift=self.shift, source_device=self.device, started_at=timezone.now())
        module = importlib.import_module('driving.migrations.0010_link_open_sessions_to_trips')
        module.link_open_sessions(apps, SimpleNamespace(connection=connection))
        older.refresh_from_db()
        open_session.refresh_from_db()
        self.assertEqual(older.trip_id, open_session.trip_id)
        self.assertEqual(DrivingTrip.objects.get().status, 'ACTIVE')
        self.assertIsNone(DrivingTrip.objects.get().completed_at)

    def test_migration_does_not_assign_unowned_legacy_sessions_to_a_trip(self):
        session = DrivingSession.objects.create(assignment=self.assignment, shift=self.shift, started_at=timezone.now())
        module = importlib.import_module('driving.migrations.0010_link_open_sessions_to_trips')
        module.link_open_sessions(apps, SimpleNamespace(connection=connection))
        session.refresh_from_db()
        self.assertIsNone(session.trip_id)
        self.assertFalse(DrivingTrip.objects.exists())
