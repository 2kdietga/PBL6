from django.urls import path
from . import device_api

urlpatterns = [
    path('pending/', device_api.pending, name='ota-device-pending'),
    path('deployments/<uuid:pk>/download/', device_api.download, name='ota-device-download'),
    path('deployments/<uuid:pk>/status/', device_api.status, name='ota-device-status'),
]
