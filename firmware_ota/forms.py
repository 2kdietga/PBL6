import hashlib
import re
import zipfile

from django import forms
from django.conf import settings

from vehicles.models import Device
from .models import SoftwareRelease


class ReleaseForm(forms.Form):
    version = forms.CharField(label='Phiên bản', max_length=64, help_text='Ví dụ: 1.0.1. Mỗi phiên bản chỉ được gửi một lần.')
    notes = forms.CharField(label='Nội dung thay đổi', widget=forms.Textarea, max_length=4000)
    artifact = forms.FileField(label='Gói cập nhật ZIP', widget=forms.FileInput(attrs={'accept': '.zip'}), help_text='Tối đa 25 MiB. Gửi lên sẽ chuyển sang chờ admin duyệt.')

    def clean_version(self):
        version = self.cleaned_data['version']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]{0,63}', version):
            raise forms.ValidationError('Phiên bản chỉ gồm chữ, số và dấu . _ + -')
        if SoftwareRelease.objects.filter(version=version).exists():
            raise forms.ValidationError('Phiên bản này đã tồn tại. Hãy dùng phiên bản mới.')
        return version

    def clean_artifact(self):
        upload = self.cleaned_data['artifact']
        if not upload.name.lower().endswith('.zip') or not 0 < upload.size <= settings.OTA_MAX_BYTES:
            raise forms.ValidationError('Chọn file ZIP không rỗng, tối đa 25 MiB.')
        if not zipfile.is_zipfile(upload):
            raise forms.ValidationError('File không phải gói ZIP hợp lệ.')
        upload.seek(0)
        digest = hashlib.sha256()
        for chunk in upload.chunks():
            digest.update(chunk)
        self.artifact_sha256 = digest.hexdigest()
        upload.seek(0)
        return upload


class DeploymentForm(forms.Form):
    device = forms.ModelChoiceField(label='Raspberry Pi nhận bản cập nhật', queryset=Device.objects.order_by('device_code'))
