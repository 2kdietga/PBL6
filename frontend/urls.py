from django.urls import path
from . import views
from violations import views as violation_views
from driving import shift_views
from driving import management_views
from . import assignment_views
from device_control import views as iot_views
from violations import video_api
from firmware_ota import views as ota_views

app_name = 'frontend'

urlpatterns = [
    path('sessions/<int:pk>/', management_views.session_detail, name='session-detail'),
    path('ota/', ota_views.index, name='ota'),
    path('ota/upload/', ota_views.upload, name='ota-upload'),
    path('ota/<uuid:pk>/', ota_views.detail, name='ota-detail'),
    path('ota/<uuid:pk>/download/', ota_views.download, name='ota-download'),
    path('ota/<uuid:pk>/review/', ota_views.review, name='ota-review'),
    path('ota/<uuid:pk>/deploy/', ota_views.deploy, name='ota-deploy'),
    path('evidence/<int:pk>/play/', video_api.play, name='evidence-play'),
    path('face-jobs/<int:pk>/status/', views.face_job_status, name='face-job-status'),
    path('face-jobs/<int:pk>/retry/', views.face_job_retry, name='face-job-retry'),
    path('iot/', iot_views.dashboard, name='iot'),
    path('iot/status/', iot_views.status, name='iot-status'),
    path('iot/<int:pk>/', iot_views.detail, name='iot-detail'),
    path('iot/<int:pk>/status/', iot_views.status, name='iot-device-status'),
    path('assignments/', assignment_views.listing, name='assignments'),
    path('shifts/', shift_views.calendar, name='shifts'),
    path('shifts/new/', shift_views.edit, name='shift-create'),
    path('shifts/report/', shift_views.report, name='shift-report'),
    path('shifts/<int:pk>/', shift_views.detail, name='shift-detail'),
    path('shifts/<int:pk>/edit/', shift_views.edit, name='shift-edit'),
    path('shifts/<int:pk>/correct/', shift_views.correct, name='shift-correct'),
    path('shifts/<int:pk>/action/', shift_views.action, name='shift-action'),
    path('shifts/<int:pk>/close/', shift_views.close, name='shift-close'),
    path('shifts/<int:pk>/delete/', shift_views.delete, name='shift-delete'),
    path('devices/<int:pk>/key/', views.device_key, name='device-key'),
    path('', views.dashboard, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'),
    path('login/', views.SignIn.as_view(), name='login'),
    path('logout/', views.SignOut.as_view(), name='logout'),
    path('password/change/', views.ChangePassword.as_view(), name='password-change'),
    path('register/', views.register, name='register'),
    path('profile/', views.profile, name='profile'),
    path('face/', views.profile, name='face'),
    path('license/', views.license_page, name='license'),
    path('drivers/<int:pk>/', views.driver_detail, name='driver-detail'),
    path('drivers/<int:pk>/action/', views.driver_action, name='driver-action'),
    path('manage/<str:key>/new/', views.edit, name='create'),
    path('manage/<str:key>/<int:pk>/', views.edit, name='edit'),
    path('manage/<str:key>/bulk-delete/', views.bulk_delete, name='bulk-delete'),
    path('assignments/<int:pk>/end/', views.end_assignment, name='assignment-end'),
    path('violations/', violation_views.listing, name='violations'),
    path('violations/<int:pk>/', violation_views.detail, name='violation-detail'),
    path('violations/<int:pk>/review/', violation_views.review, name='violation-review'),
    path('violations/<int:pk>/appeal/', violation_views.appeal_submit, name='appeal-submit'),
    path('violations/<int:pk>/appeal/review/', violation_views.appeal_review, name='appeal-review'),
]
urlpatterns += [path(f'{key}/', views.listing, {'key': key}, name=key) for key in views.ENTITIES if key != 'assignments']
urlpatterns += [path('appeals/', violation_views.appeals, name='appeals')]
