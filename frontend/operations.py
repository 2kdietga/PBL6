from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.db.models import BigIntegerField, Case, Count, F, Q, When
from django.urls import reverse
from django.utils import timezone

from driving.models import DrivingSession, DrivingShift


def query_url(route, params, **changes):
    query = params.copy()
    query.pop('page', None)
    for key, value in changes.items():
        if value is None:
            query.pop(key, None)
        else:
            query[key] = str(value)
    encoded = query.urlencode() if hasattr(query, 'urlencode') else urlencode(query)
    return reverse(route) + ('?' + encoded if encoded else '')


def filter_operations(rows, values, *, violations=False):
    prefix = 'session__' if violations else ''
    if values.get('unassigned'):
        rows = rows.filter(**{prefix + 'shift_id__isnull': True})
    if values.get('vehicle'):
        rows = rows.filter(**{prefix + 'vehicle_id': values['vehicle'].pk})
    if values.get('driver'):
        rows = rows.filter(**{prefix + 'assignment__driver_id': values['driver'].pk})
    for key in ('shift', 'session'):
        if values.get(key):
            field = prefix + 'shift_id' if key == 'shift' else 'session_id' if violations else 'pk'
            rows = rows.filter(**{field: values[key]})
    timestamp = 'detected_at' if violations else 'started_at'
    if values.get('date_from'):
        start = timezone.make_aware(datetime.combine(values['date_from'], time.min))
        rows = rows.filter(**{timestamp + '__gte': start})
    if values.get('date_to'):
        end = timezone.make_aware(datetime.combine(values['date_to'] + timedelta(days=1), time.min))
        rows = rows.filter(**{timestamp + '__lt': end})
    query = values.get('q', '')
    if query:
        condition = Q(**{prefix + 'assignment__driver__full_name__icontains': query}) | Q(**{prefix + 'vehicle__license_plate__icontains': query})
        if violations:
            condition |= Q(violation_type__name__icontains=query) | Q(violation_type__code__icontains=query)
        number = query.upper().removeprefix('VP-').removeprefix('CA-').removeprefix('#')
        if number.isascii() and number.isdecimal() and len(number) < 19:
            condition |= Q(pk=int(number)) | Q(**{prefix + 'shift_id': int(number)})
        rows = rows.filter(condition)
    return rows


def group_fields(*, violations=False):
    prefix = 'session__' if violations else ''
    return {
        'group_shift': F(prefix + 'shift_id'),
        'group_session': Case(When(**{prefix + 'shift_id__isnull': True}, then=F('session_id' if violations else 'pk')), output_field=BigIntegerField()),
    }


def enrich_groups(groups):
    """Fetch only the current page's labels, including both scheduled drivers."""
    shifts = DrivingShift.objects.select_related('assignment__driver', 'assignment__vehicle', 'second_assignment__driver', 'trip').in_bulk([row['group_shift'] for row in groups if row['group_shift']])
    sessions = DrivingSession.objects.select_related('assignment__driver', 'vehicle').in_bulk([row['group_session'] for row in groups if row['group_session']])
    for row in groups:
        shift = shifts.get(row['group_shift'])
        session = sessions.get(row['group_session'])
        row['shift'], row['session'] = shift, session
        if shift:
            row['label'] = f'Ca #{shift.pk}'
            row['vehicle'] = shift.assignment.vehicle.license_plate
            row['drivers'] = shift.assignment.driver.full_name
            if shift.second_assignment_id:
                row['drivers'] += ' / ' + shift.second_assignment.driver.full_name
            row['start'], row['end'] = shift.start_at, shift.end_at
            row['context_url'] = reverse('frontend:shift-detail', args=[shift.pk])
        else:
            row['label'] = f'Phiên #{session.pk} · Chưa gắn ca'
            row['vehicle'] = session.vehicle.license_plate
            row['drivers'] = session.assignment.driver.full_name
            row['start'], row['end'] = session.started_at, session.ended_at
            row['context_url'] = reverse('frontend:session-detail', args=[session.pk])
    return groups


def violation_counts(rows):
    return rows.aggregate(total=Count('pk'), pending=Count('pk', filter=Q(status='PENDING')),
                          approved=Count('pk', filter=Q(status='APPROVED')),
                          high_pending=Count('pk', filter=Q(status='PENDING', severity='HIGH')))
