from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase

from frontend.forms import AssignmentForm
from vehicles.models import DriverVehicleAssignment
from . import test_shifts as fixtures
from .models import DrivingShift, DrivingTrip
from .shift_forms import ShiftForm


class FinishedShiftConflictTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        fixtures.ShiftTests.setUpTestData.__func__(cls)

    def previous_shift(self, **extra):
        return fixtures.ShiftTests.create(self, start_at=self.now-timedelta(hours=2),
                                          end_at=self.now+timedelta(hours=4), **extra)

    def next_form(self, **extra):
        return ShiftForm(fixtures.ShiftTests.payload(self, **extra))

    def end_assignment_form(self, end):
        return AssignmentForm({'driver': self.driver.pk, 'vehicle': self.vehicle.pk,
            'start_at': self.assignment.start_at, 'end_at': end}, instance=DriverVehicleAssignment.objects.get(pk=self.assignment.pk))

    def test_admin_closed_shift_does_not_reserve_remaining_estimate(self):
        self.previous_shift(closed_at=self.now, closed_by=self.admin)
        form = self.next_form()
        self.assertTrue(form.is_valid(), form.errors)

    def test_device_completed_trip_does_not_reserve_remaining_estimate(self):
        old = self.previous_shift()
        DrivingTrip.objects.create(shift=old, vehicle=self.vehicle, started_at=old.start_at,
            status='COMPLETED', completed_at=self.now)
        form = self.next_form()
        self.assertTrue(form.is_valid(), form.errors)

    def test_unfinished_shift_still_blocks_overlapping_schedule(self):
        self.previous_shift()
        form = self.next_form()
        self.assertFalse(form.is_valid())
        self.assertIn('trùng thời gian', str(form.errors))

    def test_actual_overlap_is_not_erased_just_because_trip_completed(self):
        old = self.previous_shift()
        # The recorded finish still extends into the proposed next shift.
        DrivingTrip.objects.create(shift=old, vehicle=self.vehicle, started_at=old.start_at,
            status='COMPLETED', completed_at=self.now+timedelta(hours=2))
        form = self.next_form()
        self.assertFalse(form.is_valid())

    def test_exact_actual_end_boundary_is_available(self):
        self.previous_shift(closed_at=self.now+timedelta(hours=1), closed_by=self.admin)
        form = self.next_form(start_at=self.now+timedelta(hours=1))
        self.assertTrue(form.is_valid(), form.errors)

    def test_shared_shift_releases_second_driver_for_another_vehicle(self):
        second = DriverVehicleAssignment.objects.create(driver=self.other_driver, vehicle=self.vehicle,
            start_at=self.assignment.start_at, end_at=self.assignment.end_at)
        elsewhere = DriverVehicleAssignment.objects.create(driver=self.other_driver, vehicle=self.vehicle2,
            start_at=self.assignment.start_at, end_at=self.assignment.end_at)
        old = self.previous_shift(second_assignment=second)
        form = self.next_form(assignment=elsewhere.pk)
        self.assertFalse(form.is_valid())
        old.closed_at = self.now
        old.save(update_fields=['closed_at'])
        form = self.next_form(assignment=elsewhere.pk)
        self.assertTrue(form.is_valid(), form.errors)

    def test_assignment_can_end_at_actual_finish_after_admin_close(self):
        self.previous_shift(closed_at=self.now, closed_by=self.admin)
        form = self.end_assignment_form(self.now)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.end_at, self.now)

    def test_assignment_can_end_at_device_trip_finish(self):
        old = self.previous_shift()
        DrivingTrip.objects.create(shift=old, vehicle=self.vehicle, started_at=old.start_at,
            status='COMPLETED', completed_at=self.now)
        form = self.end_assignment_form(self.now)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

    def test_assignment_cannot_end_before_actual_finish(self):
        self.previous_shift(closed_at=self.now, closed_by=self.admin)
        form = self.end_assignment_form(self.now-timedelta(minutes=1))
        self.assertFalse(form.is_valid())
        self.assignment.end_at = self.now-timedelta(minutes=1)
        with self.assertRaises(ValidationError):
            self.assignment.save()

    def test_assignment_still_protects_upcoming_unfinished_shifts(self):
        self.previous_shift()
        form = self.end_assignment_form(self.now)
        self.assertFalse(form.is_valid())

    def test_legacy_writer_can_still_create_shift_without_new_close_fields(self):
        original = fixtures.ShiftTests.create(self)
        quote = connection.ops.quote_name
        columns = ', '.join(quote(field.column) for field in DrivingShift._meta.local_concrete_fields
            if not field.primary_key and field.name not in ('close_reason', 'closed_at', 'closed_by'))
        table = quote(DrivingShift._meta.db_table)
        with connection.cursor() as cursor:
            cursor.execute(f'INSERT INTO {table} ({columns}) SELECT {columns} FROM {table} WHERE id = %s RETURNING id', [original.pk])
            created_id = cursor.fetchone()[0]
        self.assertEqual(DrivingShift.objects.get(pk=created_id).close_reason, '')
