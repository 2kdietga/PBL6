from django import template
from django.utils.html import format_html

register = template.Library()

STATUS_TONES = {
    'APPROVED': 'good', 'ACTIVE': 'good', 'ONLINE': 'good',
    'PENDING': 'warn', 'INCOMPLETE': 'warn', 'MAINTENANCE': 'warn',
    'REJECTED': 'bad', 'EXPIRED': 'bad', 'OFFLINE': 'bad', 'DISABLED': 'bad',
    'STARTED': 'info', 'ENDED': 'neutral', 'INACTIVE': 'neutral', 'REVOKED': 'neutral',
}


# Model choices keep their English labels (changing them needs a migration);
# the interface shows these instead. Labels already in Vietnamese pass through.
DISPLAY_LABELS = {
    'Incomplete': 'Chưa đầy đủ', 'Pending': 'Chờ duyệt', 'Approved': 'Đã duyệt', 'Rejected': 'Bị từ chối',
    'Expired': 'Hết hạn', 'Started': 'Đang lái', 'Ended': 'Đã kết thúc',
    'Active': 'Đang hoạt động', 'Inactive': 'Ngừng hoạt động', 'Liquidated': 'Đã thanh lý',
    'Maintenance': 'Bảo trì',
    'Truck': 'Xe tải', 'Bus': 'Xe khách',
}


def display_label(label):
    return DISPLAY_LABELS.get(str(label), label)


def display_choices(choices):
    return [(value, display_label(label)) for value, label in choices]


@register.simple_tag
def status_badge(code, label):
    """Keep the readable label and escape it while adding a semantic color."""
    return format_html('<span class="tag {}">{}</span>', STATUS_TONES.get(code, 'neutral'), display_label(label))
