import re
from urllib.parse import urlencode, urlsplit

from django.core.paginator import Paginator
from django.db.models import Case, Count, IntegerField, Max, Q, When
from django.http import QueryDict
from django.urls import reverse

from frontend.operation_forms import ViolationFilter
from frontend.operations import enrich_groups, filter_operations, group_fields, query_url, violation_counts
from frontend.views import page
from .models import Violation


def filtered_violations(params):
    params = params.copy()
    if 'status' not in params:
        params['status'] = 'PENDING'
    form = ViolationFilter(params)
    rows = Violation.objects.all()
    if not form.is_valid():
        return form, rows.none()
    rows = filter_operations(rows, form.cleaned_data, violations=True)
    for key in ('severity', 'violation_type'):
        if form.cleaned_data.get(key):
            rows = rows.filter(**{key: form.cleaned_data[key]})
    return form, rows


def listing(request):
    form, base = filtered_violations(request.GET)
    state = form.cleaned_data.get('status', 'PENDING')
    rows = base if state == 'all' else base.filter(status=state)
    events = request.GET.get('view') == 'events' or bool(request.GET.get('shift') or request.GET.get('session'))
    params = request.GET.copy()
    params['status'] = state
    context = dict(title='Vi phạm', filters=form, stats=violation_counts(base), is_events=events,
                   groups_url=query_url('frontend:violations', params, view='groups', shift=None, session=None),
                   events_url=query_url('frontend:violations', params, view='events'),
                   clear_url=reverse('frontend:violations'),
                   all_url=query_url('frontend:violations', params, status='all'),
                   approved_url=query_url('frontend:violations', params, status='APPROVED'),
                   pending_url=query_url('frontend:violations', params, status='PENDING'),
                   high_url=query_url('frontend:violations', params, status='PENDING', severity='HIGH'))
    if events:
        rows = rows.select_related('violation_type', 'session__assignment__driver', 'session__vehicle', 'session__shift').annotate(
            urgency=Case(When(status='PENDING', severity='HIGH', then=0), When(status='PENDING', then=1), default=2, output_field=IntegerField())).order_by('urgency', '-detected_at', '-pk')
        pagination = Paginator(rows, 20).get_page(request.GET.get('page'))
        context['events'] = [{'violation': item, 'url': reverse('frontend:violation-detail', args=[item.pk]) + '?' + urlencode({'back': request.get_full_path()})} for item in pagination]
    else:
        groups = base.order_by().values(**group_fields(violations=True)).annotate(
            total=Count('pk'), pending=Count('pk', filter=Q(status='PENDING')),
            approved=Count('pk', filter=Q(status='APPROVED')),
            high_pending=Count('pk', filter=Q(status='PENDING', severity='HIGH')),
            matching=Count('pk', filter=Q() if state == 'all' else Q(status=state)), last_event=Max('detected_at'),
        ).filter(matching__gt=0).order_by('-high_pending', '-pending', '-last_event', 'group_shift', 'group_session')
        pagination = Paginator(groups, 20).get_page(request.GET.get('page'))
        cards = enrich_groups(list(pagination))
        for card in cards:
            card['url'] = query_url('frontend:violations', params, view='events', shift=card['group_shift'], session=card['group_session'])
        context['groups'] = cards
    context.update(pagination=pagination, pagination_query=query_url('frontend:violations', params).split('?', 1)[-1])
    scope = None
    if form.cleaned_data.get('shift'):
        from driving.models import DrivingShift
        scope = DrivingShift.objects.filter(pk=form.cleaned_data['shift']).first()
        if scope:
            context.update(scope_label=f'Ca #{scope.pk}', scope_url=reverse('frontend:shift-detail', args=[scope.pk]))
    elif form.cleaned_data.get('session'):
        from driving.models import DrivingSession
        scope = DrivingSession.objects.filter(pk=form.cleaned_data['session']).first()
        if scope:
            context.update(scope_label=f'Phiên #{scope.pk}', scope_url=reverse('frontend:session-detail', args=[scope.pk]))
    return page(request, 'operations/violations.html', **context)


def review_navigation(request, violation):
    """Only allow known relative workspace URLs; carry the list filters across review."""
    raw = request.POST.get('back') or request.GET.get('back', '')
    if len(raw) > 4000:
        raw = ''
    try:
        parsed = urlsplit(raw)
    except ValueError:
        raw, parsed = '', urlsplit('')
    safe = not parsed.scheme and not parsed.netloc and re.fullmatch(r'/(violations/|sessions/(\d+/)?|shifts/\d+/)', parsed.path or '')
    if safe:
        back = raw
    else:
        back = reverse('frontend:violations') + '?' + urlencode({'view': 'events', 'status': 'all',
            'shift' if violation.session.shift_id else 'session': violation.session.shift_id or violation.session_id})
    parsed = urlsplit(back)
    if parsed.path == reverse('frontend:violations'):
        form, rows = filtered_violations(QueryDict(parsed.query))
    else:
        rows = Violation.objects.all()
        shift_match = re.fullmatch(r'/shifts/(\d+)/', parsed.path)
        session_match = re.fullmatch(r'/sessions/(\d+)/', parsed.path)
        if shift_match:
            rows = rows.filter(session__shift_id=int(shift_match[1]))
        elif session_match:
            rows = rows.filter(session_id=int(session_match[1]))
        else:
            rows = rows.filter(session_id=violation.session_id)
    queue = rows.filter(status='PENDING').exclude(pk=violation.pk).annotate(
        urgency=Case(When(severity='HIGH', then=0), default=1, output_field=IntegerField())).order_by('urgency', '-detected_at', '-pk')
    # Continue after the current record, then wrap, so skipping never bounces between two records.
    urgency = 0 if violation.severity == 'HIGH' else 1
    following = queue.filter(Q(urgency__gt=urgency) | Q(urgency=urgency, detected_at__lt=violation.detected_at)
        | Q(urgency=urgency, detected_at=violation.detected_at, pk__lt=violation.pk)).first() or queue.first()
    return {'review_back': back, 'pending_left': queue.count(),
            'next_pending_url': reverse('frontend:violation-detail', args=[following.pk]) + '?' + urlencode({'back': back}) if following else '',
            'review_detail_url': reverse('frontend:violation-detail', args=[violation.pk]) + ('?' + urlencode({'back': back}) if safe else '')}
