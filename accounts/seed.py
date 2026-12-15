from django.conf import settings
from django.contrib.auth.hashers import make_password


def ensure_admin(user_model) -> None:
    """Create the admin from ADMIN_EMAIL / ADMIN_PASSWORD if it does not exist yet.

    Takes the model class so it works with both the real and the migration-state model.
    """
    email = settings.ADMIN_EMAIL.strip().lower()
    if not email or user_model.objects.filter(email=email).exists():
        return
    user_model.objects.create(
        email=email,
        full_name="Quản trị viên",
        role="admin",
        is_active=True,
        password=make_password(settings.ADMIN_PASSWORD),
    )
