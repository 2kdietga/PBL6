from django.conf import settings
from django.http import FileResponse
from django.views.decorators.http import require_safe


@require_safe
def google_site_verification(request):
    return FileResponse(
        (settings.BASE_DIR / 'google647ba2ba1332fe05.html').open('rb'),
        content_type='text/html',
    )
