from datetime import date, datetime, time, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Q, Prefetch
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.concurrency import revision
from accounts.models import DriverProfile
from vehicles.models import Vehicle
from frontend.views import admin_required, is_admin, page
from .models import DrivingShift, DrivingSession
from .shift_forms import ShiftForm, ShiftCorrectionForm
from .shift_services import attendance, monthly_summaries, save_shift, shift_action, correct_shift, delete_shift


def visible(user):
    rows = DrivingShift.objects.select_related('assignment__driver', 'assignment__vehicle',
        'second_assignment__driver', 'trip', 'closed_by', 'replacement__assignment__driver', 'replacement__second_assignment__driver').prefetch_related(
            Prefetch('sessions', queryset=DrivingSession.objects.select_related('assignment__driver').order_by('started_at', 'pk')))
    return rows if is_admin(user) else rows.filter(Q(assignment__driver__user=user) | Q(second_assignment__driver__user=user))


VEHICLE_COLORS = 8  # .vehicle-0 … .vehicle-7 in ui.css
DECISION_TONES = {'ON_TIME': 'good', 'LATE': 'warn', 'ABSENT': 'bad', 'EXCUSED': 'neutral'}


def shift_tone(shift, actual, now):
    """Tag color matching the label chosen by attendance()."""
    if shift.cancelled or shift.closed_at:
        return 'neutral'
    if shift.decision:
        return DECISION_TONES.get(shift.decision, 'neutral')
    if actual['first']:
        return DECISION_TONES[actual['punctuality']]
    if now < shift.start_at:
        return 'info'
    return 'warn' if now < shift.end_at else 'bad'


def calendar_items(shifts):
    """Shifts with attendance, vehicle color and status color, ready for a template."""
    now = timezone.now()
    # Rank over the whole fleet keeps a vehicle's color the same in every week and filter.
    ranks = {pk: rank % VEHICLE_COLORS for rank, pk in enumerate(Vehicle.objects.order_by('pk').values_list('pk', flat=True))}
    items = []
    for shift in shifts:
        actual = attendance(shift, now)
        items.append({'shift': shift, 'attendance': actual, 'color': ranks.get(shift.assignment.vehicle_id, 0),
                      'tone': shift_tone(shift, actual, now)})
    return items


@login_required
def calendar(request):
    try:
        day = date.fromisoformat(request.GET.get('week', ''))
    except (ValueError, TypeError):
        day = timezone.localdate()
    monday = day - timedelta(days=day.weekday())
    # Bound navigation to ordinary application dates.
    if not 2000 <= monday.year <= 2099:
        monday = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
    start = timezone.make_aware(datetime.combine(monday, time.min))
    end = start + timedelta(days=7)
    scope = visible(request.user)
    driver_id, vehicle_id = request.GET.get('driver', ''), request.GET.get('vehicle', '')
    if is_admin(request.user) and driver_id.isascii() and driver_id.isdecimal() and len(driver_id) <= 18:
        scope = scope.filter(Q(assignment__driver_id=driver_id) | Q(second_assignment__driver_id=driver_id))
    if vehicle_id.isascii() and vehicle_id.isdecimal() and len(vehicle_id) <= 18:
        scope = scope.filter(assignment__vehicle_id=vehicle_id)
    rows = scope.filter(start_at__lt=end, end_at__gt=start)
    ongoing = [{'shift': shift, 'attendance': attendance(shift)} for shift in scope.filter(trip__status='ACTIVE').order_by('start_at')[:20]]
    shifts = calendar_items(rows)
    legend = {item['shift'].assignment.vehicle.license_plate: item['color'] for item in shifts if not item['shift'].cancelled}
    days = []
    for offset in range(7):
        current = monday + timedelta(days=offset)
        days.append({'date': current, 'today': current == timezone.localdate(),
                     'items': [item for item in shifts
                               if timezone.localtime(item['shift'].start_at).date() <= current
                               <= timezone.localtime(item['shift'].end_at-timedelta(microseconds=1)).date()]})
    return page(request, 'shift_calendar.html', title='Lịch lái', days=days, week=monday,
        ongoing=ongoing, legend=sorted(legend.items()),
        previous=monday-timedelta(days=7), next_week=monday+timedelta(days=7),
        drivers=DriverProfile.objects.order_by('full_name') if is_admin(request.user) else [],
        vehicles=Vehicle.objects.filter(driver_assignments__driver__user=request.user).distinct() if not is_admin(request.user) else Vehicle.objects.order_by('license_plate'),
        selected_driver=driver_id, selected_vehicle=vehicle_id)


@admin_required
def edit(request, pk=None):
    shift = get_object_or_404(visible(request.user), pk=pk) if pk else None
    form = ShiftForm(request.POST or None, instance=shift)
    if request.method == 'POST' and form.is_valid():
        try:
            saved = save_shift(form, request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, 'Đã lưu lịch ca lái.')
            return redirect('frontend:shift-detail', pk=saved.pk)
    return page(request, 'form.html', title='Sửa ca lái' if shift else 'Tạo ca lái', form=form,
                note='Một ca có một hoặc hai tài xế cùng xe. Ca phải nằm trong thời hạn phân công của cả hai và không trùng ca khác. Kết thúc phiên của người đang lái trước khi người còn lại xác thực để nhận lượt. Lịch khóa khi ca đã bắt đầu.')


@login_required
def detail(request, pk):
    shift = get_object_or_404(visible(request.user), pk=pk)
    actual = attendance(shift)
    management_context = {}
    if is_admin(request.user):
        from frontend.operations import query_url, violation_counts
        from violations.models import Violation
        from django.db.models import Count
        shift_sessions = DrivingSession.objects.filter(shift=shift).select_related('assignment__driver', 'vehicle').annotate(
            pending_count=Count('violations', filter=Q(violations__status='PENDING')),
            approved_count=Count('violations', filter=Q(violations__status='APPROVED'))).order_by('started_at', 'pk')
        management_context = dict(violation_stats=violation_counts(Violation.objects.filter(session__shift=shift)),
            management_sessions=shift_sessions[:20], management_session_count=actual['count'],
            management_sessions_url=query_url('frontend:sessions', {}, view='sessions', shift=pk),
            management_violations_url=query_url('frontend:violations', {}, view='events', status='all', shift=pk),
            management_pending_url=query_url('frontend:violations', {}, view='events', status='PENDING', shift=pk))
    second_driver = bool(shift.second_assignment_id and shift.second_assignment.driver.user_id == request.user.pk)
    trip = actual['trip']
    return page(request, 'shift_detail.html', title=f'Ca lái #{shift.pk}', shift=shift, actual=actual, tone=shift_tone(shift, actual, timezone.now()),
                version=revision(shift), audits=shift.audits.all() if is_admin(request.user) else [],
                my_acknowledged_at=shift.second_acknowledged_at if second_driver else shift.acknowledged_at,
                my_explanation=shift.second_explanation if second_driver else shift.explanation,
                can_correct=not shift.cancelled and not shift.closed_at and not shift.decision and not actual['active'] and not actual['trip_active'],
                can_edit=not shift.cancelled and not shift.closed_at and not shift.decision and shift.start_at > timezone.now() and not actual['count'],
                can_delete=not actual['count'] and not shift.closed_at,
                can_close=not shift.cancelled and not actual['completed'] and not actual['active'],
                trip_events=trip.events.select_related('session__assignment__driver')[:20] if trip and is_admin(request.user) else [],
                decisions=DrivingShift.Decision.choices, **management_context)


@admin_required
@require_POST
def close(request, pk):
    from .admin_shift_services import close_shift
    get_object_or_404(DrivingShift, pk=pk)
    try:
        close_shift(pk, request.POST.get('version'), request.user, request.POST.get('reason'))
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, 'Đã kết thúc ca và hoàn tất chuyến nếu có. Lịch sử phiên được giữ nguyên.')
    return redirect('frontend:shift-detail', pk=pk)


@admin_required
@require_POST
def delete(request, pk):
    get_object_or_404(DrivingShift, pk=pk)
    try:
        delete_shift(pk, request.POST.get('version'), request.user)
    except DrivingShift.DoesNotExist:
        messages.info(request, 'Lịch lái này đã được xóa.')
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return redirect('frontend:shift-detail', pk=pk)
    else:
        messages.success(request, 'Đã xóa lịch lái chưa có phiên.')
    return redirect('frontend:shifts')


@admin_required
def correct(request, pk):
    original = get_object_or_404(visible(request.user), pk=pk)
    form = ShiftCorrectionForm(request.POST or None, original=original,
        initial={field: getattr(original, field) for field in
                 ('assignment', 'second_assignment', 'start_at', 'end_at', 'early_minutes', 'grace_minutes', 'note')})
    if request.method == 'POST' and form.is_valid():
        try:
            new = correct_shift(pk, form, request.user)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            messages.success(request, 'Đã điều chỉnh lịch do nhầm phân công và tạo ca thay thế.')
            return redirect('frontend:shift-detail', pk=new.pk)
    return page(request, 'form.html', title=f'Điều chỉnh lịch do nhầm phân công · ca #{pk}', form=form,
        back_url=reverse('frontend:shift-detail', args=[pk]),
        note='Kết thúc tất cả phiên lái trước khi điều chỉnh. Ca cũ và các phiên được giữ lại, ca cũ không tính đánh giá chấp hành. Chọn phân công và thời gian mới trong tương lai để tạo ca thay thế; bắt buộc nhập lý do.')


@login_required
@require_POST
def action(request, pk):
    get_object_or_404(visible(request.user), pk=pk)
    try:
        shift_action(pk, request.POST, request.user)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, 'Đã cập nhật ca lái.')
    return redirect('frontend:shift-detail', pk=pk)


@login_required
def report(request):
    try:
        month = datetime.strptime(request.GET.get('month', ''), '%Y-%m').date()
        if not 2000 <= month.year <= 2099:
            raise ValueError
    except (ValueError, TypeError):
        month = timezone.localdate().replace(day=1)
    rows = DriverProfile.objects.order_by('full_name')
    if not is_admin(request.user):
        rows = rows.filter(user=request.user)
    driver_id = request.GET.get('driver', '')
    if driver_id.isascii() and driver_id.isdecimal() and len(driver_id) <= 18:
        rows = rows.filter(pk=driver_id)
    from django.core.paginator import Paginator
    pagination = Paginator(rows, 20).get_page(request.GET.get('page'))
    drivers = list(pagination)
    summaries = monthly_summaries([driver.pk for driver in drivers], month)
    return page(request, 'shift_report.html', title='Chấp hành lịch lái', month=month, selected_driver=driver_id,
                pagination=pagination, reports=[{'driver': d, 'stats': summaries[d.pk]} for d in drivers])
