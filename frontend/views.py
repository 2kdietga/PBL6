from functools import wraps
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView, PasswordChangeView
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models.deletion import ProtectedError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.http import JsonResponse
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from accounts.models import User, DriverProfile, DriverLicense, FaceProfile, FaceProcessingJob
from accounts.face_jobs import retry_face_job
from accounts.templatetags.status_tags import display_choices, display_label, status_badge
from accounts.media_services import MediaError
from accounts.profile_services import save_profile, save_license
from accounts.concurrency import revision, require_revision
from driving.models import DrivingSession
from vehicles.assignment_services import revoke_driver_assignments
from vehicles.models import Vehicle, VehicleType, DriverVehicleAssignment, Device
from violations.models import Violation, ViolationType
from violations.forms import ViolationTypeForm
from .forms import RegisterForm, ProfileForm, LicenseForm, VehicleForm, VehicleTypeForm, AssignmentForm, DeviceForm, ChangePasswordForm


def is_admin(user):
    return user.is_authenticated and (user.role == 'ADMIN' or user.is_superuser)


def admin_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not is_admin(request.user): raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


ADMIN_MENU = [
    ('dashboard', 'Tổng quan'), ('shifts', 'Lịch lái'), ('assignments', 'Phân công'), ('sessions', 'Phiên lái'),
    ('violations', 'Vi phạm'), ('appeals', 'Kháng cáo'),
    ('drivers', 'Tài xế'), ('vehicles', 'Phương tiện'), ('devices', 'Thiết bị'),
    ('catalogs', 'Loại xe'), ('violation-types', 'Loại vi phạm'), ('ota', 'Phiên bản phần mềm'),
    ('password-change', 'Đổi mật khẩu'),
]
DRIVER_MENU = [('dashboard', 'Tổng quan'), ('profile', 'Hồ sơ cá nhân'), ('license', 'Giấy phép lái xe'), ('vehicles', 'Xe được giao'), ('shifts', 'Lịch lái'), ('sessions', 'Phiên lái của tôi'), ('violations', 'Vi phạm của tôi'), ('appeals', 'Kháng cáo'), ('password-change', 'Đổi mật khẩu')]
TECHNICIAN_MENU = [('ota', 'Phiên bản phần mềm'), ('password-change', 'Đổi mật khẩu')]


def navigation_for(user):
    if is_admin(user):
        return ADMIN_MENU
    return TECHNICIAN_MENU if getattr(user, 'role', '') == 'TECHNICIAN' else DRIVER_MENU


def page(request, template, **context):
    admin = is_admin(request.user)
    current = request.resolver_match.url_name
    if current in ('iot', 'iot-detail'):
        current = 'devices'
    active = {'home': 'dashboard', 'driver-detail': 'drivers', 'driver-action': 'drivers',
              'violation-detail': 'violations', 'violation-review': 'violations', 'session-detail': 'sessions', 'face': 'profile',
              'appeal-submit': 'violations', 'appeal-review': 'appeals', 'shift-create': 'shifts', 'shift-edit': 'shifts', 'shift-detail': 'shifts', 'shift-action': 'shifts', 'shift-report': 'shifts', 'device-key': 'devices'}.get(current, current)
    if current in ('create', 'edit'):
        active = request.resolver_match.kwargs.get('key', current)
    if current.startswith('ota'):
        active = 'ota'
    context.update(is_admin=admin, is_technician=getattr(request.user, 'role', '') == 'TECHNICIAN',
                   navigation=navigation_for(request.user), active_page=active)
    return render(request, template, context)


class SignIn(LoginView):
    template_name = 'auth.html'
    redirect_authenticated_user = True
    extra_context = {'title': 'Đăng nhập'}

    def get_success_url(self):
        if self.request.user.role == 'TECHNICIAN' and not is_admin(self.request.user):
            return reverse('frontend:ota')
        return super().get_success_url()


class SignOut(LogoutView):
    next_page = 'frontend:login'


class ChangePassword(PasswordChangeView):
    template_name = 'password_change.html'
    form_class = ChangePasswordForm
    success_url = reverse_lazy('frontend:password-change')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        admin = is_admin(self.request.user)
        context.update(title='Đổi mật khẩu', is_admin=admin,
                       is_technician=self.request.user.role == 'TECHNICIAN',
                       navigation=navigation_for(self.request.user))
        return context

    def form_valid(self, form):
        # Django hashes the password and retains only the current session's auth hash.
        response = super().form_valid(form)
        messages.success(self.request, 'Đã đổi mật khẩu thành công. Bạn vẫn đăng nhập trên thiết bị này.')
        return response


def register(request):
    if request.user.is_authenticated: return redirect('frontend:dashboard')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save(commit=False)
        user.role = 'USER'
        user.save()
        login(request, user)
        messages.success(request, 'Đã tạo tài khoản. Vui lòng bổ sung hồ sơ tài xế.')
        return redirect('frontend:profile')
    return page(request, 'auth.html', title='Đăng ký tài xế', form=form, register=True)


def scoped(request, model):
    rows = model.objects.all()
    if is_admin(request.user): return rows
    if model is Vehicle:
        now = timezone.now()
        return rows.filter(Q(driver_assignments__end_at__isnull=True) | Q(driver_assignments__end_at__gt=now),
                           driver_assignments__driver__user=request.user, driver_assignments__start_at__lte=now,
                           driver_assignments__cancelled_at__isnull=True).distinct()
    if model is DrivingSession: return rows.filter(assignment__driver__user=request.user)
    raise PermissionDenied


@login_required
def dashboard(request):
    vehicles, sessions = scoped(request, Vehicle), scoped(request, DrivingSession)
    session_counts = sessions.aggregate(
        started=Count('pk', filter=Q(status=DrivingSession.Status.STARTED)),
        ended=Count('pk', filter=Q(status=DrivingSession.Status.ENDED)),
    )
    stats = [
        ('Phương tiện', vehicles.count(), reverse('frontend:vehicles')),
        ('Phiên đang lái', session_counts['started'], reverse('frontend:sessions') + '?status=STARTED'),
        ('Phiên đã kết thúc', session_counts['ended'], reverse('frontend:sessions') + '?status=ENDED'),
    ]
    pending_profiles = pending_violations = 0
    if is_admin(request.user):
        pending_profiles = DriverProfile.objects.filter(approval_status='PENDING').count()
        pending_violations = Violation.objects.filter(status=Violation.Status.PENDING).count()
    return page(request, 'dashboard.html', title='Tổng quan', stats=stats,
                pending_profiles=pending_profiles, pending_violations=pending_violations,
                sessions=sessions.select_related('assignment__driver', 'assignment__vehicle').order_by('-started_at')[:10])


ENTITIES = {
    'violation-types': (ViolationType, ViolationTypeForm, 'Loại vi phạm', ['Mã', 'Tên loại', 'Mức độ mặc định', 'Mô tả'], ['code', 'name', 'description']),
    'vehicles': (Vehicle, VehicleForm, 'Phương tiện', ['Biển số', 'Loại xe', 'Hãng xe', 'GPLX yêu cầu', 'Trạng thái'], ['license_plate', 'vehicle_type__name', 'brand']),
    'catalogs': (VehicleType, VehicleTypeForm, 'Loại xe', ['Tên loại', 'Nhóm', 'Mô tả'], ['name', 'description']),
    'assignments': (DriverVehicleAssignment, AssignmentForm, 'Phân công xe', ['Tài xế', 'Phương tiện', 'Bắt đầu', 'Kết thúc'], ['driver__full_name', 'vehicle__license_plate']),
    'devices': (Device, DeviceForm, 'Thiết bị', ['Mã', 'Tên', 'Xe', 'Trạng thái', 'Kết nối gần nhất'], ['device_code', 'name', 'vehicle__license_plate']),
    'drivers': (DriverProfile, None, 'Tài xế', ['Họ tên', 'Điện thoại', 'Hồ sơ', 'Tài khoản'], ['full_name', 'phone', 'user__username']),
    'sessions': (DrivingSession, None, 'Phiên lái xe', ['Mã', 'Tài xế', 'Xe', 'Bắt đầu', 'Kết thúc', 'Trạng thái'], ['assignment__driver__full_name', 'assignment__vehicle__license_plate']),
}


def display_date(value):
    return timezone.localtime(value).strftime('%d/%m/%Y %H:%M') if value else '—'


def cells(key, obj):
    if key == 'violation-types': return [obj.code, obj.name, obj.default_severity.label, obj.description]
    if key == 'vehicles': return [obj.license_plate, obj.vehicle_type.name, obj.brand, obj.required_license_class or 'Chưa đủ thông số', status_badge(obj.status, obj.get_status_display())]
    if key == 'catalogs': return [obj.name, display_label(obj.get_category_display()), obj.description]
    if key == 'drivers': return [obj.full_name, obj.phone, status_badge(obj.approval_status, obj.get_approval_status_display()), status_badge('ACTIVE' if obj.user.is_active else 'DISABLED', 'Hoạt động' if obj.user.is_active else 'Đã vô hiệu hóa')]
    return [obj.pk, obj.assignment.driver.full_name, obj.assignment.vehicle.license_plate, display_date(obj.started_at), display_date(obj.ended_at), status_badge(obj.status, obj.get_status_display())]


@login_required
def listing(request, key):
    if key == 'sessions' and is_admin(request.user):
        from driving.management_views import sessions
        return sessions(request)
    if key == 'devices':
        from device_control.views import dashboard
        return dashboard(request)
    model, form, title, columns, fields = ENTITIES[key]
    rows = scoped(request, model) if key in ('vehicles', 'sessions') else model.objects.all() if is_admin(request.user) else None
    if rows is None: raise PermissionDenied
    query = request.GET.get('q', '').strip()
    if query:
        condition = Q()
        for field in fields: condition |= Q(**{field + '__icontains': query})
        rows = rows.filter(condition)
    state_field = 'approval_status' if key == 'drivers' else 'status'
    choices = display_choices(model._meta.get_field(state_field).choices) if key in ('vehicles', 'drivers', 'sessions') else []
    state = request.GET.get('status', '')
    if state and state in dict(choices): rows = rows.filter(**{state_field: state})
    pagination = Paginator(rows.select_related().order_by('-pk'), 20).get_page(request.GET.get('page'))
    result = []
    for obj in pagination:
        url = reverse('frontend:driver-detail', args=[obj.pk]) if key == 'drivers' else reverse('frontend:edit', args=[key, obj.pk]) if form and is_admin(request.user) else ''
        result.append({'id': obj.pk, 'cells': cells(key, obj), 'url': url})
    return page(request, 'list.html', title=title, key=key, columns=columns, rows=result, pagination=pagination, query=query, choices=choices, selected_status=state, can_add=bool(form and is_admin(request.user)), can_bulk_delete=bool(key == 'catalogs' and is_admin(request.user)))


@admin_required
def edit(request, key, pk=None):
    if key not in ENTITIES or ENTITIES[key][1] is None: raise PermissionDenied
    model, form_class, title, *_ = ENTITIES[key]
    with transaction.atomic():
        if key == 'assignments' and request.method == 'POST':
            driver_ids = list(DriverVehicleAssignment.objects.filter(pk=pk).values_list('driver_id', flat=True)) if pk else []
            submitted = request.POST.get('driver', '')
            if submitted.isascii() and submitted.isdecimal() and len(submitted) <= 18:
                driver_ids.append(int(submitted))
            # Serialize validation and writes for the same driver.
            list(DriverProfile.objects.select_for_update().filter(pk__in=driver_ids).order_by('pk'))
        obj = get_object_or_404(model.objects.select_for_update(), pk=pk) if pk else None
        cancelled_assignment = key == 'assignments' and obj and obj.cancelled_at
        form = form_class(request.POST or None, instance=obj)
        if cancelled_assignment:
            for field in form.fields.values():
                field.disabled = True
        elif request.method == 'POST' and form.is_valid():
            form.save()
            messages.success(request, 'Đã lưu dữ liệu.')
            return redirect('frontend:' + key)
    now = timezone.now()
    can_end = bool(key == 'assignments' and obj and not cancelled_assignment
                   and obj.start_at < now and (obj.end_at is None or obj.end_at > now))
    return page(request, 'device_control/form.html' if key == 'devices' else 'form.html', title=('Cập nhật · ' if pk else 'Thêm · ') + title, form=form,
                key_device=obj if key == 'devices' else None, key_version=revision(obj) if key == 'devices' else None,
                end_assignment=obj if can_end else None, back_url=reverse('frontend:' + key),
                read_only=cancelled_assignment, status='Đã hủy' if cancelled_assignment else '',
                status_code='CANCELLED' if cancelled_assignment else '')


@never_cache
@admin_required
@require_POST
def device_key(request, pk):
    from vehicles.device_keys import replace_key
    if not request.user.is_active:
        raise PermissionDenied
    action = request.POST.get('action')
    if action not in ('issue', 'rotate', 'revoke'):
        raise PermissionDenied
    with transaction.atomic():
        device = get_object_or_404(Device.objects.select_for_update(), pk=pk)
        try:
            require_revision(request.POST.get('version'), device)
            if action == 'issue' and device.api_key_hash:
                raise ValidationError('Thiết bị đã có khóa. Hãy tải lại trang để cấp lại.')
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
            return redirect('frontend:edit', key='devices', pk=pk)
        secret = replace_key(device, revoke=action == 'revoke')
    if action == 'revoke':
        messages.success(request, 'Đã thu hồi khóa API của thiết bị.')
        return redirect('frontend:edit', key='devices', pk=pk)
    # Only this response contains the plaintext; never store it in session/messages.
    response = page(request, 'device_key.html', title='Khóa API thiết bị',
                    device=device, device_token=secret)
    response['Referrer-Policy'] = 'no-referrer'
    return response


@admin_required
@require_POST
def end_assignment(request, pk):
    with transaction.atomic():
        assignment = get_object_or_404(DriverVehicleAssignment.objects.select_for_update(), pk=pk)
        now = timezone.now()
        if assignment.cancelled_at or (assignment.end_at is not None and assignment.end_at <= now):
            messages.info(request, 'Phân công này đã kết thúc.')
        elif assignment.start_at >= now:
            messages.error(request, 'Phân công chưa bắt đầu, không thể kết thúc ngay.')
        else:
            assignment.end_at = now
            try:
                assignment.save(update_fields=['end_at', 'updated_at'])
            except ValidationError as exc:
                messages.error(request, ' '.join(exc.messages))
            else:
                messages.success(request, 'Đã kết thúc phân công ngay tại thời điểm hiện tại.')
    return redirect('frontend:assignments')


@admin_required
@require_POST
def bulk_delete(request, key):
    if key != 'catalogs':
        raise PermissionDenied
    raw_ids = request.POST.getlist('selected')
    if not raw_ids:
        messages.error(request, 'Vui lòng chọn ít nhất một loại xe cần xóa.')
        return redirect('frontend:catalogs')
    if len(raw_ids) > 100 or any(not value.isdigit() for value in raw_ids):
        raise PermissionDenied

    selected_ids = set(map(int, raw_ids))
    deleted, protected = [], []
    with transaction.atomic():
        existing_ids = set(VehicleType.objects.filter(pk__in=selected_ids).values_list('pk', flat=True))
        if existing_ids != selected_ids:
            messages.error(request, 'Danh sách đã thay đổi. Vui lòng tải lại trang và chọn lại.')
            return redirect('frontend:catalogs')
        for vehicle_type in VehicleType.objects.select_for_update().filter(pk__in=selected_ids).order_by('pk'):
            if vehicle_type.vehicles.exists():
                protected.append(vehicle_type.name)
                continue
            try:
                with transaction.atomic():
                    name = vehicle_type.name
                    vehicle_type.delete()
                    deleted.append(name)
            except ProtectedError:
                protected.append(vehicle_type.name)

    if deleted:
        messages.success(request, f'Đã xóa {len(deleted)} loại xe: {", ".join(deleted)}.')
    if protected:
        messages.error(request, f'Không thể xóa {len(protected)} loại xe đang được phương tiện sử dụng: {", ".join(protected)}.')
    return redirect('frontend:catalogs')


@login_required
def profile(request):
    if is_admin(request.user): raise PermissionDenied
    obj = DriverProfile.objects.filter(user=request.user).first()
    face = FaceProfile.objects.filter(driver=obj).first() if obj else None
    form = ProfileForm(request.POST or None, request.FILES or None, instance=obj)
    if request.method == 'POST' and form.is_valid():
        try:
            save_profile(form, request.user)
            messages.success(request, 'Đã lưu hồ sơ.' + (' Ảnh đang được xử lý nền, bạn có thể tiếp tục làm việc khác.' if (form.cleaned_data.get('avatar') or form.cleaned_data.get('extra_images') or form.cleaned_data.get('clear_extra_images')) else ''))
            return redirect('frontend:profile')
        except (MediaError, ValidationError) as exc:
            form.add_error(None, exc if isinstance(exc, ValidationError) else str(exc))
    return page(request, 'form.html', title='Hồ sơ cá nhân', form=form, face=face, reviewed=obj, status_code=obj.approval_status if obj else '', status=obj.get_approval_status_display() if obj else 'Chưa có hồ sơ', note='Chọn một ảnh đại diện và tối đa 4 ảnh khuôn mặt bổ sung, mỗi ảnh tối đa 5 MB. Bộ ảnh mới cần được quản trị viên duyệt lại.')


@login_required
@never_cache
def face_job_status(request, pk):
    jobs = FaceProcessingJob.objects.all() if is_admin(request.user) else FaceProcessingJob.objects.filter(driver__user=request.user)
    job = get_object_or_404(jobs, pk=pk)
    return JsonResponse({'status': job.status, 'label': job.get_status_display(), 'error': job.error,
                         'token': str(job.token), 'active': job.status in ('QUEUED', 'RUNNING')})


@login_required
@require_POST
def face_job_retry(request, pk):
    jobs = FaceProcessingJob.objects.all() if is_admin(request.user) else FaceProcessingJob.objects.filter(driver__user=request.user)
    job = get_object_or_404(jobs, pk=pk)
    try:
        retry_face_job(job.driver_id, request.POST.get('token'))
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.success(request, 'Đã gửi lại yêu cầu xử lý ảnh nền.')
    return redirect(reverse('frontend:driver-detail', args=[job.driver_id]) + '?tab=profile'
                    if is_admin(request.user) else reverse('frontend:profile'))


@login_required
def license_page(request):
    if is_admin(request.user): raise PermissionDenied
    driver = DriverProfile.objects.filter(user=request.user).first()
    if not driver:
        messages.info(request, 'Vui lòng tạo hồ sơ trước khi thêm GPLX.')
        return redirect('frontend:profile')
    obj = DriverLicense.objects.filter(driver=driver).first()
    form = LicenseForm(request.POST or None, request.FILES or None, instance=obj)
    if request.method == 'POST' and form.is_valid():
        try:
            save_license(form, driver)
            messages.success(request, 'Đã lưu GPLX và gửi chờ duyệt.')
            return redirect('frontend:license')
        except (MediaError, ValidationError) as exc:
            form.add_error(None, exc if isinstance(exc, ValidationError) else str(exc))
    return page(request, 'form.html', title='Giấy phép lái xe', form=form, license=obj, reviewed=obj, status_code=obj.effective_status if obj else '', status=obj.get_effective_status_display() if obj else 'Chưa có GPLX', note='Tải ảnh rõ nét cả hai mặt GPLX (JPG, PNG hoặc WebP, tối đa 5 MB/ảnh). Để giữ ảnh hiện tại, không chọn ảnh mới. Thông tin cập nhật sẽ được gửi chờ duyệt.')


@admin_required
def driver_detail(request, pk):
    from .driver_overview import driver_overview
    driver = get_object_or_404(DriverProfile.objects.select_related('user'), pk=pk)
    license = DriverLicense.objects.filter(driver=driver).first()
    face = FaceProfile.objects.filter(driver=driver).first()
    driver_tab = request.GET.get('tab') if request.GET.get('tab') in ('sessions', 'violations', 'profile') else 'overview'
    period = request.GET.get('period', 'all')
    period = period if period in ('all', '30', '90') else 'all'
    missing = driver.missing_requirements
    notice = ('Hồ sơ chưa đầy đủ: ' + ', '.join(missing) + '.') if missing else (
        'Cần duyệt GPLX còn hạn và khuôn mặt trước khi duyệt toàn bộ hồ sơ.' if not driver.can_approve else '')
    return page(request, 'driver_detail.html', title=driver.full_name, driver=driver, license=license, face=face,
                face_job=FaceProcessingJob.objects.filter(driver=driver).first(),
                overview=driver_overview(driver, period) if driver_tab != 'profile' else {'period': period},
                driver_tab=driver_tab, can_reject=not missing,
                profile_requirements_notice=notice,
                driver_version=revision(driver), license_version=revision(license), face_version=revision(face))


REJECT_ACTIONS = ('reject', 'face-reject', 'face-redo', 'license-reject', 'license-redo')
REJECTION_REASON_MAX = 1000


@admin_required
@require_POST
def driver_action(request, pk):
    with transaction.atomic():
        # Same lock order as save_profile: user -> driver -> license/face.
        user_id = get_object_or_404(DriverProfile, pk=pk).user_id
        user = User.objects.select_for_update().get(pk=user_id)
        driver = get_object_or_404(DriverProfile.objects.select_for_update(), pk=pk)
        action = request.POST.get('action')
        rejecting = action in REJECT_ACTIONS
        reason = request.POST.get('reason', '').replace('\r\n', '\n').strip() if rejecting else ''
        target = driver
        if action in ('face-approve', 'face-reject', 'face-redo'):
            target = get_object_or_404(FaceProfile.objects.select_for_update(), driver=driver)
        elif action in ('license-approve', 'license-reject', 'license-redo'):
            target = get_object_or_404(DriverLicense.objects.select_for_update(), driver=driver)
        if action not in ('enable', 'disable'):
            try:
                require_revision(request.POST.get('version'), target)
            except ValidationError as exc:
                messages.error(request, ' '.join(exc.messages))
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
        if rejecting and not 1 <= len(reason) <= REJECTION_REASON_MAX:
            messages.error(request, 'Vui lòng nhập lý do để tài xế biết cần sửa gì.' if not reason
                           else f'Lý do tối đa {REJECTION_REASON_MAX} ký tự.')
            return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
        if action in ('approve', 'reject'):
            # An incomplete profile cannot hold REJECTED: DriverProfile.save() recomputes its status.
            if action == 'reject' and driver.missing_requirements:
                messages.error(request, 'Hồ sơ còn thiếu dữ liệu nên chưa thể từ chối. Hãy từ chối riêng GPLX hoặc ảnh khuôn mặt nếu cần.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            if action == 'approve' and not driver.can_approve:
                messages.error(request, 'Chưa thể duyệt hồ sơ: cần đủ thông tin, GPLX còn hạn được duyệt và ảnh khuôn mặt được duyệt.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            driver.approval_status = 'APPROVED' if action == 'approve' else 'REJECTED'
            driver.rejection_reason = reason
            driver.save(update_fields=['approval_status', 'rejection_reason', 'updated_at'])
        elif action in ('enable', 'disable'):
            if user.pk == request.user.pk or is_admin(user): raise PermissionDenied
            user.is_active = action == 'enable'
            user.save(update_fields=['is_active'])
            if not user.is_active:
                revoke_driver_assignments(driver, request.user)
        elif action in ('face-approve', 'face-reject', 'face-redo'):
            face = target
            if action == 'face-redo' and face.approval_status != 'APPROVED':
                messages.error(request, 'Chỉ ảnh khuôn mặt đã duyệt mới có thể yêu cầu làm lại.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            if action != 'face-redo' and face.approval_status != 'PENDING':
                messages.error(request, 'Ảnh khuôn mặt này đã được xử lý. Chỉ ảnh đang chờ duyệt mới có thể duyệt hoặc từ chối.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            if action == 'face-approve' and not face.embedding:
                messages.error(request, 'Hồ sơ chưa có vector khuôn mặt.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            face.approval_status = 'APPROVED' if action == 'face-approve' else 'REJECTED'
            face.rejection_reason = reason
            face.save(update_fields=['approval_status', 'rejection_reason', 'updated_at'])
        elif action in ('license-approve', 'license-reject', 'license-redo'):
            obj = target
            if action == 'license-redo' and obj.status not in ('ACTIVE', 'EXPIRED'):
                messages.error(request, 'Chỉ GPLX đã duyệt hoặc hết hạn mới có thể yêu cầu làm lại.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            if action != 'license-redo' and obj.status != 'PENDING':
                messages.error(request, 'GPLX này đã được xử lý. Chỉ GPLX đang chờ duyệt mới có thể duyệt hoặc từ chối.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            if action == 'license-approve' and obj.is_expired:
                messages.error(request, 'Không thể duyệt GPLX đã hết hạn.')
                return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
            obj.status = 'ACTIVE' if action == 'license-approve' else 'REJECTED'
            obj.rejection_reason = reason
            obj.save(update_fields=['status', 'rejection_reason', 'updated_at'])
        else: raise PermissionDenied
    if action == 'disable':
        messages.success(request, 'Đã vô hiệu hóa tài khoản và thu hồi phân công xe của tài xế.')
    elif rejecting:
        messages.success(request, 'Đã từ chối. Tài xế sẽ thấy lý do trong trang hồ sơ hoặc GPLX của mình.')
    else:
        messages.success(request, 'Đã cập nhật trạng thái.')
    return redirect(reverse('frontend:driver-detail', args=[pk]) + '?tab=profile')
