"""Main menu: a few sections, each with its related pages shown as tabs."""
from accounts.models import DriverProfile
from violations.models import Appeal, Violation

# (route of the section's first page, menu label, [(route, tab label), ...])
ADMIN_SECTIONS = [
    ('dashboard', 'Tổng quan', []),
    ('shifts', 'Lịch lái', [('shifts', 'Lịch tuần'), ('sessions', 'Phiên lái'), ('assignments', 'Phân công xe'),
                            ('shift-report', 'Báo cáo chấp hành')]),
    ('violations', 'Vi phạm', [('violations', 'Vi phạm'), ('appeals', 'Kháng cáo'), ('violation-types', 'Loại vi phạm')]),
    ('drivers', 'Tài xế', []),
    ('vehicles', 'Xe', [('vehicles', 'Danh sách xe'), ('catalogs', 'Loại xe')]),
    ('devices', 'Thiết bị', [('devices', 'Danh sách thiết bị'), ('ota', 'Phiên bản phần mềm')]),
]
DRIVER_SECTIONS = [
    ('dashboard', 'Tổng quan', []),
    ('shifts', 'Lịch lái', [('shifts', 'Lịch tuần'), ('sessions', 'Phiên đã lái'), ('vehicles', 'Xe được giao'),
                            ('shift-report', 'Báo cáo chấp hành')]),
    ('violations', 'Vi phạm', [('violations', 'Vi phạm của tôi'), ('appeals', 'Kháng cáo')]),
    ('profile', 'Hồ sơ', [('profile', 'Thông tin cá nhân'), ('license', 'Giấy phép lái xe')]),
]
TECHNICIAN_SECTIONS = [('ota', 'Phần mềm', [])]

# Pages that belong to a menu page without being one themselves.
PARENTS = {
    'home': 'dashboard', 'driver-detail': 'drivers', 'driver-action': 'drivers', 'violation-detail': 'violations',
    'violation-review': 'violations', 'session-detail': 'sessions', 'appeal-submit': 'violations', 'appeal-review': 'appeals',
    'shift-create': 'shifts', 'shift-edit': 'shifts', 'shift-detail': 'shifts', 'shift-action': 'shifts',
    'shift-correct': 'shifts', 'device-key': 'devices', 'iot-detail': 'devices',
}
ALIASES = {'face': 'profile', 'iot': 'devices'}


def pending_counts():
    return {
        'drivers': DriverProfile.objects.filter(approval_status='PENDING').count(),
        'violations': Violation.objects.filter(status='PENDING').count(),
        'appeals': Appeal.objects.filter(status='PENDING', deleted_at__isnull=True, violation__status='APPROVED').count(),
    }


def navigation_context(request, *, admin):
    technician = getattr(request.user, 'role', '') == 'TECHNICIAN'
    if not request.user.is_authenticated:
        return {'is_admin': False, 'is_technician': False, 'navigation': [], 'section_tabs': []}
    sections = ADMIN_SECTIONS if admin else TECHNICIAN_SECTIONS if technician else DRIVER_SECTIONS
    counts = pending_counts() if admin else {}
    match = request.resolver_match
    current = ALIASES.get(match.url_name, match.url_name)
    active = match.kwargs.get('key', current) if current in ('create', 'edit') else PARENTS.get(current, current)
    if active.startswith('ota'):
        active = 'ota'
    navigation, tabs = [], []
    for route, label, pages in sections:
        routes = [name for name, _ in pages] or [route]
        selected = active in routes
        navigation.append({'route': route, 'label': label, 'active': selected,
                           'count': sum(counts.get(name, 0) for name in routes)})
        # Detail pages and forms have their own back link; tabs there would only add noise.
        if selected and current in routes:
            tabs = [{'route': name, 'label': text, 'active': name == current, 'count': counts.get(name, 0)}
                    for name, text in pages]
    return {'is_admin': admin, 'is_technician': technician, 'navigation': navigation,
            'section_tabs': tabs, 'pending_counts': counts}
