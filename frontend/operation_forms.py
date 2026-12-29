from django import forms

from accounts.models import DriverProfile
from vehicles.models import Vehicle
from violations.models import Violation, ViolationType


class OperationFilter(forms.Form):
    q = forms.CharField(label='Tìm kiếm', required=False, max_length=150,
                        widget=forms.TextInput(attrs={'placeholder': 'Tên tài xế, biển số hoặc mã…'}))
    date_from = forms.DateField(label='Từ ngày', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    date_to = forms.DateField(label='Đến ngày', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    vehicle = forms.ModelChoiceField(label='Xe', required=False, empty_label='Tất cả xe', queryset=Vehicle.objects.order_by('license_plate'))
    driver = forms.ModelChoiceField(label='Tài xế', required=False, empty_label='Tất cả tài xế', queryset=DriverProfile.objects.order_by('full_name'))
    shift = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1, widget=forms.HiddenInput)
    session = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1, widget=forms.HiddenInput)
    unassigned = forms.BooleanField(required=False, widget=forms.HiddenInput)

    # Always visible; every other visible field sits under "Lọc thêm".
    PRIMARY = ('q', 'status', 'severity')

    def primary_fields(self):
        return [field for field in self.visible_fields() if field.name in self.PRIMARY]

    def extra_fields(self):
        return [field for field in self.visible_fields() if field.name not in self.PRIMARY]

    def extra_active(self):
        return sum(bool(field.value()) for field in self.extra_fields())

    def clean(self):
        values = super().clean()
        start, end = values.get('date_from'), values.get('date_to')
        if start and end and start > end:
            raise forms.ValidationError('Ngày bắt đầu phải trước hoặc bằng ngày kết thúc.')
        if any(day and not 2000 <= day.year <= 2099 for day in (start, end)):
            raise forms.ValidationError('Chọn ngày trong khoảng năm 2000–2099.')
        return values


class ViolationFilter(OperationFilter):
    status = forms.ChoiceField(label='Trạng thái', choices=[('PENDING', 'Chờ xác nhận'), ('all', 'Tất cả trạng thái'), *[item for item in Violation.Status.choices if item[0] != 'PENDING']])
    severity = forms.ChoiceField(label='Mức độ', required=False, choices=[('', 'Tất cả mức độ'), *Violation.Severity.choices])
    violation_type = forms.ModelChoiceField(label='Loại vi phạm', required=False, empty_label='Tất cả loại vi phạm', queryset=ViolationType.objects.all())


class SessionFilter(OperationFilter):
    status = forms.ChoiceField(label='Trạng thái phiên', choices=[('all', 'Tất cả trạng thái'), ('STARTED', 'Đang lái'), ('ENDED', 'Đã kết thúc')])
