from accounts.models import DriverProfile


def account_face(request):
    """Expose the signed-in user's current face image to the shared header."""
    if not request.user.is_authenticated:
        return {'account_face': None}
    is_admin = request.user.is_superuser or request.user.role == 'ADMIN'
    profiles = DriverProfile.objects.select_related('face_profile')
    fields = ['face_profile__face_image_url']
    if not is_admin:
        profiles = profiles.select_related('face_job')
        fields.extend(['face_job__status', 'face_job__error', 'face_job__token'])
    profile = profiles.only(*fields).filter(user=request.user).first()
    if profile is None:
        return {'account_face': None, 'account_face_job': None}
    return {
        'account_face': getattr(profile, 'face_profile', None),
        'account_face_job': None if is_admin else getattr(profile, 'face_job', None),
    }
