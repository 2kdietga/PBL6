from django import forms
from .protocol import PARAMETERS, defaults


class AIConfigForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    action = forms.ChoiceField(choices=[('save', 'Lưu'), ('reset', 'Khôi phục')], required=False, widget=forms.HiddenInput)

    def __init__(self, data=None, **kwargs):
        self.unexpected_fields = set()
        if data is not None:
            self.unexpected_fields = set(data) - PARAMETERS.keys() - {'version', 'action', 'csrfmiddlewaretoken'}
            if data.get('action') == 'reset':
                data = data.copy()
                for key, value in defaults().items():
                    data[key] = value
        super().__init__(data, **kwargs)
        for name, (default, low, high, label) in PARAMETERS.items():
            self.fields[name] = forms.FloatField(label=label, min_value=low, max_value=high,
                help_text=f'Phạm vi {low}–{high} · Mặc định {default}', widget=forms.NumberInput(attrs={'step': 'any'}))

    def clean(self):
        cleaned = super().clean()
        if self.unexpected_fields:
            raise forms.ValidationError('Yêu cầu chứa tham số ngoài danh sách cho phép.')
        return cleaned

    def parameters(self):
        return {key: self.cleaned_data[key] for key in PARAMETERS}
