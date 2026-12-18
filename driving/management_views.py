from django.core.paginator import Paginator
from django.db.models import Count, Max, Min, Q
from django.shortcuts import get_object_or_404
from django.urls import reverse

from frontend.operation_forms import SessionFilter
from frontend.operations import enrich_groups, filter_operations, group_fields, query_url, violation_counts
from frontend.views import admin_required, page
from violations.models import Violation
from .models import DrivingSession, DrivingShift


@admin_required
def sessions(request):
    params = request.GET.copy()
    params.setdefault('status', 'all')
    form = SessionFilter(params)
    base = filter_operations(DrivingSession.objects.all(), form.cleaned_data) if form.is_valid() else DrivingSession.objects.none()
    state = form.cleaned_data.get('status', 'all')
    rows = base if state == 'all' else base.filter(status=state)
    individual = params.get('view') == 'sessions' or bool(params.get('shift') or params.get('session'))
    stats = base.aggregate(total=Count('pk'), active=Count('pk', filter=Q(status='STARTED')), unassigned=Count('pk', filter=Q(shift__isnull=True)))
    context = dict(title='Phiên lái', filters=form, is_sessions=individual, stats=stats,
                   groups_url=query_url('frontend:sessions', params, view='groups', shift=None, session=None),
                   sessions_url=query_url('frontend:sessions', params, view='sessions'),
                   active_url=query_url('frontend:sessions', params, status='STARTED'),
                   unassigned_url=query_url('frontend:sessions', params, unassigned='1', shift=None, session=None),
                   total_url=query_url('frontend:sessions', params, status='all'),
                   all_scopes_url=query_url('frontend:sessions', params, unassigned=None, shift=None, session=None),
                   clear_url=reverse('frontend:sessions'))
    if form.cleaned_data.get('shift'):
        shift = DrivingShift.objects.filter(pk=form.cleaned_data['shift']).first()
        if shift:
            context.update(scope_label=f'Ca #{shift.pk}', scope_url=reverse('frontend:shift-detail', args=[shift.pk]))
    elif form.cleaned_data.get('session'):
        session = DrivingSession.objects.filter(pk=form.cleaned_data['session']).first()
        if session:
            context.update(scope_label=f'Phiên #{session.pk}', scope_url=reverse('frontend:session-detail', args=[session.pk]))
    if individual:
        rows = rows.select_related('assignment__driver', 'vehicle', 'shift', 'trip').annotate(
            pending_count=Count('violations', filter=Q(violations__status='PENDING'), distinct=True),
            approved_count=Count('violations', filter=Q(violations__status='APPROVED'), distinct=True),
        ).order_by('-started_at', '-pk')
        pagination = Paginator(rows, 20).get_page(params.get('page'))
        context['sessions'] = pagination
    else:
        groups = rows.order_by().values(**group_fields()).annotate(
            session_count=Count('pk', distinct=True), active_count=Count('pk', filter=Q(status='STARTED'), distinct=True),
            pending=Count('violations', filter=Q(violations__status='PENDING'), distinct=True),
            approved=Count('violations', filter=Q(violations__status='APPROVED'), distinct=True),
            first_session=Min('started_at'), last_session=Max('started_at'),
            open_trip_count=Count('trip_id', filter=Q(trip__status='ACTIVE'), distinct=True),
        ).order_by('-open_trip_count', '-active_count', '-last_session', 'group_shift', 'group_session')
        pagination = Paginator(groups, 20).get_page(params.get('page'))
        cards = enrich_groups(list(pagination))
        for card in cards:
            card['url'] = query_url('frontend:sessions', params, view='sessions', shift=card['group_shift'], session=card['group_session'])
            card['violations_url'] = query_url('frontend:violations', {}, view='events', status='all', shift=card['group_shift'], session=card['group_session'])
        context['groups'] = cards
    context.update(pagination=pagination, pagination_query=query_url('frontend:sessions', params).split('?', 1)[-1])
    return page(request, 'operations/sessions.html', **context)


@admin_required
def session_detail(request, pk):
    session = get_object_or_404(DrivingSession.objects.select_related('assignment__driver', 'vehicle', 'shift', 'trip'), pk=pk)
    violations = Violation.objects.filter(session=session)
    return page(request, 'operations/session_detail.html', title=f'Phiên lái #{pk}', session=session,
                stats=violation_counts(violations), violations_url=query_url('frontend:violations', {}, view='events', status='all', session=pk),
                approved_url=query_url('frontend:violations', {}, view='events', status='APPROVED', session=pk),
                pending_url=query_url('frontend:violations', {}, view='events', status='PENDING', session=pk))
