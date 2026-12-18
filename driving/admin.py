from django.contrib import admin
from django import forms

from .models import DrivingSession, DrivingShift, ShiftAudit, DrivingTrip, TripEvent


class DrivingSessionForm(forms.ModelForm):
    class Meta:
        model = DrivingSession
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        assignment = cleaned.get('assignment')
        if assignment:
            self.instance.vehicle_id = assignment.vehicle_id
        return cleaned


@admin.register(DrivingSession)
class DrivingSessionAdmin(admin.ModelAdmin):
    form = DrivingSessionForm
    list_display = ('id', 'assignment', 'vehicle', 'source_device', 'status', 'started_at', 'ended_at')
    list_filter = ('status',)
    search_fields = ('assignment__driver__full_name', 'vehicle__license_plate', 'source_device__device_code')
    autocomplete_fields = ('assignment',)
    readonly_fields = ('vehicle', 'source_device', 'shift', 'trip', 'end_reason', 'created_at', 'updated_at')
    list_select_related = ('assignment__driver', 'assignment__vehicle', 'vehicle', 'source_device')

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj:
            fields += ('assignment',)
            if obj.status == 'ENDED':
                fields += ('status', 'started_at', 'ended_at')
        return fields


@admin.register(DrivingShift)
class DrivingShiftAdmin(admin.ModelAdmin):
    list_display = ('id', 'assignment', 'start_at', 'end_at', 'cancelled', 'decision')
    list_filter = ('cancelled', 'decision')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ShiftAudit)
class ShiftAuditAdmin(DrivingShiftAdmin):
    list_display = ('id', 'shift', 'actor_name', 'action', 'created_at')
    list_filter = ('action',)


@admin.register(DrivingTrip)
class DrivingTripAdmin(DrivingShiftAdmin):
    list_display = ('id', 'shift', 'vehicle', 'status', 'started_at', 'completed_at')
    list_filter = ('status',)


@admin.register(TripEvent)
class TripEventAdmin(DrivingShiftAdmin):
    list_display = ('id', 'trip', 'session', 'event', 'reason', 'created_at')
    list_filter = ('event',)
