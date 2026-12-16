"""
ASGI config for config project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

django_application = get_asgi_application()

from channels.auth import AuthMiddlewareStack
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from django.urls import path
from device_control.livecam import CameraConsumer, ViewerConsumer

application = ProtocolTypeRouter({
    'http': django_application,
    'websocket': URLRouter([
        path('ws/livecam/device/<str:code>/', CameraConsumer.as_asgi()),
        path('ws/livecam/view/<int:pk>/', AllowedHostsOriginValidator(
            AuthMiddlewareStack(ViewerConsumer.as_asgi()))),
    ]),
})
