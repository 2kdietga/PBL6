from django import forms
from django.db.models import Q
from django.utils import timezone

from accounts.concurrency import revision
from vehicles.models import DriverVehicleAssignment, Vehicle
from .models import DrivingShift


class AssignmentChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, assignment):
        start = timezone.localtime(assignment.start_at).strftime('%d/%m/%Y %H:%M')
        end = timezone.localtime(assignment.end_at).strftime('%d/%m/%Y %H:%M') if assignment.end_at else 'Không thời hạn'
        return f'{assignment.driver.full_name} · {start} → {end}'


class AssignmentSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if value and hasattr(value, 'instance'):
            option['attrs']['data-vehicle'] = value.instance.vehicle_id
            option['attrs']['data-driver'] = value.instance.driver_id
        return option


class ShiftForm(forms.ModelForm):
    vehicle = forms.ModelChoiceField(queryset=Vehicle.objects.order_by('license_plate'), label='Xe',
        help_text='Chọn xe trước để xem các tài xế được phân công cho xe này.',
        widget=forms.Select(attrs={'data-shift-vehicle': ''}))
    assignment = AssignmentChoiceField(queryset=DriverVehicleAssignment.objects.none(), label='Tài xế',
        widget=AssignmentSelect(attrs={'data-shift-driver': 'primary'}),
        help_text='Chọn tài xế được phân công cho xe đã chọn; gồm cả phân công sắp bắt đầu.')
    version = forms.CharField(widget=forms.HiddenInput, required=False)
    second_assignment = AssignmentChoiceField(queryset=DriverVehicleAssignment.objects.none(), required=False,
        widget=AssignmentSelect(attrs={'data-shift-driver': 'secondary'}),
        label='Tài xế thứ hai (không bắt buộc)',
        help_text='Chọn phân công của tài xế khác trên cùng xe. Hai người thay phiên lái trong cùng ca.')
    reason = forms.CharField(label='Lý do sửa lịch', required=False, max_length=2000)

    class Meta:
        model = DrivingShift
        fields = ('assignment', 'second_assignment', 'start_at', 'end_at', 'early_minutes', 'grace_minutes', 'note')
        labels = dict(assignment='Phân công tài xế / xe', start_at='Bắt đầu ca', end_at='Dự kiến kết thúc',
                      early_minutes='Cho phép bắt đầu sớm (phút)', grace_minutes='Cho phép trễ (phút)', note='Ghi chú')
        widgets = {key: forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')
                   for key in ('start_at', 'end_at')}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        assignments = DriverVehicleAssignment.objects.select_related('driver', 'vehicle')
        available = Q(cancelled_at__isnull=True) & (Q(end_at__isnull=True) | Q(end_at__gt=timezone.now()))
        self.fields['second_assignment'].queryset = assignments.filter(
            available | Q(pk=self.instance.second_assignment_id)
        ).order_by('driver__full_name', 'start_at', 'pk')
        if self.instance.pk:
            # Keep the historical assignment visible when inspecting an existing shift.
            assignments = assignments.filter(pk=self.instance.assignment_id)
        else:
            assignments = assignments.filter(available)
        self.fields['assignment'].queryset = assignments.order_by('driver__full_name', 'start_at', 'pk')
        self.order_fields(('vehicle', 'assignment', 'second_assignment', 'start_at', 'end_at',
                           'early_minutes', 'grace_minutes', 'note', 'reason', 'version'))
        initial_assignment = self.initial.get('assignment')
        if initial_assignment:
            if not isinstance(initial_assignment, DriverVehicleAssignment):
                initial_assignment = DriverVehicleAssignment.objects.filter(pk=initial_assignment).first()
            if initial_assignment:
                self.initial['vehicle'] = initial_assignment.vehicle_id
        self.initial['version'] = revision(self.instance)
        self.fields['early_minutes'].max_value = 120
        self.fields['grace_minutes'].max_value = 60
        self.fields['note'].max_length = 2000
        self.fields['end_at'].help_text = 'Giờ dự kiến để lên lịch. Ca chỉ hoàn tất khi tài xế xác nhận kết thúc chuyến trên thiết bị.'
        if self.instance.pk:
            self.fields['vehicle'].disabled = True
            self.fields['vehicle'].help_text = 'Xe gắn với ca này; dùng điều chỉnh lịch nếu đã chọn nhầm xe.'
            self.fields['assignment'].disabled = True
            self.fields['assignment'].help_text = 'Phân công gắn với ca này; không thể thay đổi.'
            self.fields['reason'].required = True

    def clean(self):
        cleaned = super().clean()
        vehicle = cleaned.get('vehicle')
        if vehicle:
            for name in ('assignment', 'second_assignment'):
                assignment = cleaned.get(name)
                if assignment and assignment.vehicle_id != vehicle.pk:
                    self.add_error(name, 'Tài xế phải được phân công cho xe đã chọn.')
        return cleaned

    def clean_start_at(self):
        value = self.cleaned_data['start_at']
        if value <= timezone.now():
            raise forms.ValidationError('Cần lên lịch trước giờ bắt đầu ca.')
        return value


class ShiftCorrectionForm(ShiftForm):
    def __init__(self, *args, original, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.replaces = original
        self.initial['version'] = revision(original)
        self.fields['reason'].required = True
        self.fields['reason'].label = 'Lý do nhầm phân công'
