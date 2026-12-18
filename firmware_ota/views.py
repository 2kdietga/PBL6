from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST

from frontend.views import admin_required, is_admin, page
from .forms import DeploymentForm, ReleaseForm
from .models import DeviceUpdate, SoftwareRelease
from .services import create_update, review_release


def ota_required(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_active or not (is_admin(request.user) or request.user.role == 'TECHNICIAN'):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


@ota_required
def index(request):
    releases = SoftwareRelease.objects.select_related('uploaded_by', 'reviewed_by').order_by('-created_at')
    return page(request, 'firmware_ota/index.html', title='Phiên bản phần mềm', releases=Paginator(releases, 20).get_page(request.GET.get('page')))


@ota_required
def upload(request):
    if request.user.role != 'TECHNICIAN':
        raise PermissionDenied
    form = ReleaseForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        release = SoftwareRelease(version=form.cleaned_data['version'], notes=form.cleaned_data['notes'],
                                  uploaded_by=request.user, sha256=form.artifact_sha256,
                                  size_bytes=form.cleaned_data['artifact'].size)
        try:
            with transaction.atomic():
                release.artifact.save('release.zip', form.cleaned_data['artifact'], save=False)
                release.save(force_insert=True)
        except IntegrityError:
            if release.artifact:
                release.artifact.storage.delete(release.artifact.name)
            form.add_error('version', 'Phiên bản này vừa được gửi. Hãy dùng phiên bản mới.')
        except OSError:
            if release.artifact:
                release.artifact.storage.delete(release.artifact.name)
            form.add_error('artifact', 'Không lưu được ZIP trên server. Vui lòng thử lại.')
        else:
            messages.success(request, 'Đã gửi bản phát hành để admin duyệt.')
            return redirect('frontend:ota-detail', pk=release.pk)
    return page(request, 'firmware_ota/upload.html', title='Gửi bản phát hành', form=form)


@ota_required
def detail(request, pk):
    release = get_object_or_404(SoftwareRelease.objects.select_related('uploaded_by', 'reviewed_by'), pk=pk)
    updates = DeviceUpdate.objects.filter(release=release).select_related('device', 'requested_by').order_by('-created_at')[:50]
    return page(request, 'firmware_ota/detail.html', title=f'Phiên bản {release.version}', release=release, updates=updates, deploy_form=DeploymentForm())


def artifact_response(release):
    try:
        stream = release.artifact.open('rb') if release.artifact else None
    except FileNotFoundError:
        stream = None
    if stream is None:
        raise Http404('File ZIP không còn trên server.')
    response = FileResponse(stream, as_attachment=True, filename=f'savelife-{release.version}.zip', content_type='application/zip')
    response['Cache-Control'] = 'no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@ota_required
def download(request, pk):
    return artifact_response(get_object_or_404(SoftwareRelease, pk=pk))


@admin_required
@require_POST
def review(request, pk):
    get_object_or_404(SoftwareRelease, pk=pk)
    action = request.POST.get('action')
    if action not in ('approve', 'reject'):
        raise PermissionDenied
    try:
        review_release(pk, request.user, action == 'approve', request.POST.get('note', ''))
        messages.success(request, 'Đã duyệt. Chọn Pi và bấm triển khai để gửi MQTT.' if action == 'approve' else 'Đã từ chối bản phát hành.')
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
    return redirect('frontend:ota-detail', pk=pk)


@admin_required
@require_POST
def deploy(request, pk):
    get_object_or_404(SoftwareRelease, pk=pk)
    form = DeploymentForm(request.POST)
    if form.is_valid():
        try:
            create_update(pk, form.cleaned_data['device'].pk, request.user)
            messages.success(request, 'Đã tạo yêu cầu. Worker MQTT sẽ thông báo cho Pi; thiết bị offline sẽ nhận khi kết nối lại.')
        except (ValidationError, IntegrityError) as exc:
            messages.error(request, ' '.join(exc.messages) if isinstance(exc, ValidationError) else 'Thiết bị đã có yêu cầu đang xử lý.')
    else:
        messages.error(request, 'Vui lòng chọn một thiết bị hợp lệ.')
    return redirect('frontend:ota-detail', pk=pk)
