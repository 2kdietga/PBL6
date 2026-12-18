from django import forms

from .models import Violation, ViolationType


class ViolationTypeForm(forms.ModelForm):
    class Meta:
        model = ViolationType
        fields = ('code', 'name', 'description')
        labels = dict(code='Mã loại vi phạm', name='Tên loại vi phạm', description='Mô tả')

    def clean_code(self):
        return ViolationType.normalize_code(self.cleaned_data['code'])


class ViolationTypeChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'{obj} — {obj.default_severity.label}'


class ViolationReviewForm(forms.ModelForm):
    violation_type = ViolationTypeChoiceField(queryset=ViolationType.objects.all(), label='Loại vi phạm',
        help_text='Mức độ được xác định tự động theo loại vi phạm.')

    class Meta:
        model = Violation
        fields = ('violation_type', 'admin_note')
        labels = dict(admin_note='Ghi chú của quản trị viên')


class AppealForm(forms.Form):
    content = forms.CharField(label='Lý do kháng cáo', max_length=5000,
                              widget=forms.Textarea(attrs={'rows': 5}),
                              help_text='Nêu rõ lý do và thông tin để quản trị viên xem xét. Mỗi vi phạm chỉ được kháng cáo một lần.')


class AppealReviewForm(forms.Form):
    admin_response = forms.CharField(label='Phản hồi cho tài xế', max_length=5000,
                                     widget=forms.Textarea(attrs={'rows': 4}))
