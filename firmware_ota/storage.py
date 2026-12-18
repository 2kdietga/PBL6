import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class PrivateOTAStorage(FileSystemStorage):
    @property
    def base_location(self):
        return settings.OTA_ROOT

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def url(self, name):
        raise ValueError('OTA files are available only through authenticated endpoints.')


def release_path(instance, filename):
    return f'releases/{instance.pk}.zip'
