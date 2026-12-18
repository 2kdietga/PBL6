from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.utils.deprecation import MiddlewareMixin


class TechnicianAccessMiddleware(MiddlewareMixin):
    """Enforce the technician workspace even when other URLs are entered manually."""
    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if not user.is_authenticated or user.is_superuser or user.role != 'TECHNICIAN':
            return None
        match = request.resolver_match
        if match.namespace == 'frontend':
            if match.url_name in ('home', 'dashboard', 'login', 'register'):
                return redirect('frontend:ota')
            if match.url_name.startswith('ota') or match.url_name in ('logout', 'password-change'):
                return None
        raise PermissionDenied
