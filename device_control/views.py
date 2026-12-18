from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods
from frontend.views import admin_required, page
from vehicles.models import Device
from .forms import AIConfigForm
from .models import AIConfig, WorkerHealth
from .protocol import PARAMETERS, defaults, validate_parameters
from .services import connection_label, save_config, worker_available


def device_rows(device_id=None):
    health = WorkerHealth.objects.filter(pk=1).first()
    now = timezone.now()
    rows = []
    devices = Device.objects.select_related('vehicle', 'ai_config', 'mqtt_connection').order_by('device_code')
    if device_id is not None:
        devices = devices.filter(pk=device_id)
    for device in devices:
        config = getattr(device, 'ai_config', None)
        connection = getattr(device, 'mqtt_connection', None)
        label = connection_label(connection, health, now)
        rows.append({'id': device.pk, 'code': device.device_code, 'name': device.name,
            'vehicle': device.vehicle.license_plate, 'connection': label,
            'ai': ('Đang chạy' if connection.ai_running else 'Đã dừng') if label == 'Online' else 'Không xác định',
            'heartbeat': connection.last_heartbeat_at.isoformat() if connection and connection.last_heartbeat_at else '—',
            'desired': config.desired_version if config else 0, 'applied': config.applied_version if config else 0,
            'sync': config.get_sync_status_display() if config else 'Chưa cấu hình',
            'error': config.last_error if config else '',
            'applied_at': config.applied_at.isoformat() if config and config.applied_at else None,
            'updated_at': config.updated_at.isoformat() if config else None,
            'runtime': connection.runtime_config_version if connection else 0})
    return rows, worker_available(health, now)


@admin_required
@require_GET
@never_cache
def dashboard(request):
    rows, available = device_rows()
    query = request.GET.get('q', '').strip()
    if query:
        rows = [row for row in rows if query.casefold() in ' '.join((row['code'], row['name'], row['vehicle'])).casefold()]
    choices = ('Online', 'Offline', 'Mất tín hiệu', 'Không xác định')
    selected = request.GET.get('connection', '')
    if selected not in choices:
        selected = ''
    counts = [{'label': label, 'count': sum(row['connection'] == label for row in rows)} for label in choices]
    visible_count = sum(not selected or row['connection'] == selected for row in rows)
    return page(request, 'device_control/dashboard.html', title='Thiết bị', rows=rows,
        available=available, query=query, connection_choices=choices, selected_connection=selected,
        connection_counts=counts, visible_count=visible_count)


@admin_required
@require_GET
@never_cache
def status(request, pk=None):
    if pk is not None:
        device = get_object_or_404(Device, pk=pk)
    rows, available = device_rows(pk)
    query = request.GET.get('q', '').strip()
    if pk is None and query:
        rows = [row for row in rows if query.casefold() in ' '.join((row['code'], row['name'], row['vehicle'])).casefold()]
    data = {'devices': rows, 'worker_available': available}
    if pk is not None:
        config = AIConfig.objects.filter(device=device).first()
        data['applied_parameters'] = {
            key: config.applied_parameters[key] for key in PARAMETERS if key in config.applied_parameters
        } if config else {}
        data['events'] = list(device.mqtt_events.order_by('-created_at').values('message', 'created_at')[:30])
    return JsonResponse(data)


@admin_required
@require_http_methods(['GET', 'POST'])
@never_cache
def detail(request, pk):
    device = get_object_or_404(Device.objects.select_related('vehicle'), pk=pk)
    config = AIConfig.objects.filter(device=device).first() or AIConfig(device=device, desired_version=0)
    try:
        parameters = validate_parameters(config.parameters)
        needs_update = False
    except ValueError:
        parameters = defaults()
        needs_update = True
    form = AIConfigForm(request.POST if request.method == 'POST' else None,
        initial={'version': config.desired_version, **parameters})
    if request.method == 'POST' and form.is_valid():
        reset = form.cleaned_data['action'] == 'reset'
        try:
            save_config(device.pk, form.parameters(), form.cleaned_data['version'], actor_id=request.user.pk, reset=reset)
        except (ValidationError, ValueError) as exc:
            form.add_error(None, exc)
        else:
            message = 'Đã lưu cấu hình mặc định.' if reset else 'Đã lưu cấu hình.'
            messages.success(request, f'{message} Chờ Raspberry Pi xác nhận áp dụng.')
            return redirect(reverse('frontend:iot-detail', args=[pk]) + '#configuration')
    return page(request, 'device_control/detail.html', title=f'Thiết bị · {device.device_code}',
        device=device, config=config, form=form, needs_update=needs_update,
        applied_parameters=[(label, config.applied_parameters[key]) for key, (_, _, _, label) in PARAMETERS.items()
                            if key in config.applied_parameters],
        events=device.mqtt_events.order_by('-created_at')[:30],
        parameter_labels={key: spec[3] for key, spec in PARAMETERS.items()})
