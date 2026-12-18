from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .forms import ViolationTypeForm
from .models import Appeal, Evidence, Violation, ViolationType, ViolationReview, VideoUpload


@admin.register(ViolationType)
class ViolationTypeAdmin(admin.ModelAdmin):
    form = ViolationTypeForm
    list_display = ('code', 'name', 'default_severity_label')
    search_fields = ('code', 'name')

    @admin.display(description='Mức độ mặc định')
    def default_severity_label(self, obj):
        return obj.default_severity.label


class ReadOnlyAdmin(admin.ModelAdmin):
    actions = None
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Violation)
class ViolationAdmin(ReadOnlyAdmin):
    list_display = ('id', 'session', 'violation_type', 'severity', 'detected_at', 'status', 'review_link')
    list_filter = ('status', 'severity', 'violation_type')
    search_fields = ('session__assignment__driver__full_name', 'session__assignment__vehicle__license_plate')
    list_select_related = ('violation_type', 'session__assignment__driver', 'session__assignment__vehicle')
    readonly_fields = ('review_link',)

    @admin.display(description='Xem / xác nhận')
    def review_link(self, obj):
        return format_html('<a href="{}">Mở trang vi phạm</a>', reverse('frontend:violation-detail', args=[obj.pk]))


@admin.register(Evidence)
class EvidenceAdmin(ReadOnlyAdmin):
    list_display = ('id', 'violation_id', 'type', 'captured_at', 'review_link')
    list_filter = ('type',)
    readonly_fields = ('review_link',)

    @admin.display(description='Xem vi phạm')
    def review_link(self, obj):
        return format_html('<a href="{}">Mở trang vi phạm</a>', reverse('frontend:violation-detail', args=[obj.violation_id]))


@admin.register(Appeal)
class AppealAdmin(ReadOnlyAdmin):
    list_display = ('id', 'violation_id', 'status', 'created_at', 'resolved_at', 'deleted_at', 'review_link')
    list_filter = ('status',)
    readonly_fields = ('review_link',)

    @admin.display(description='Xử lý kháng cáo')
    def review_link(self, obj):
        return format_html('<a href="{}">Mở kháng cáo</a>', reverse('frontend:violation-detail', args=[obj.violation_id]))


@admin.register(ViolationReview)
class ViolationReviewAdmin(ReadOnlyAdmin):
    list_display = ('id', 'violation_id', 'reviewer_name', 'action', 'created_at')
    list_filter = ('action',)


@admin.register(VideoUpload)
class VideoUploadAdmin(ReadOnlyAdmin):
    list_display = ('id', 'violation_id', 'state', 'duration', 'size_bytes', 'updated_at')
    list_filter = ('state',)
    search_fields = ('public_id',)
