import pytest
from rest_framework.test import APIClient


@pytest.fixture(autouse=True)
def _fast_settings(settings):
    settings.PASSWORD_HASHERS = [
        "django.contrib.auth.hashers.MD5PasswordHasher",
        "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    ]
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.TEST_HOOKS = True


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def make_user(db):
    from accounts.models import User

    def make(role="member", email=None, password="password-123", full_name="Test User"):
        make.counter += 1
        email = email or f"{role}{make.counter}@example.com"
        return User.objects.create_user(email, password, full_name=full_name, role=role)

    make.counter = 0
    return make


@pytest.fixture
def auth(make_user):
    """Return an APIClient authenticated as a fresh user of the given role."""
    from accounts.services import issue_token

    def client_for(role="member", **kwargs):
        user = kwargs.pop("user", None) or make_user(role, **kwargs)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token(user)}")
        client.user = user
        return client

    return client_for


@pytest.fixture
def set_now(db):
    from core import clock

    def set_(value):
        clock.set_override(value)

    return set_


@pytest.fixture
def make_class(make_user):
    from datetime import timedelta

    from core import clock
    from studio.models import StudioClass

    def make(**kwargs):
        kwargs.setdefault("instructor", make_user("instructor"))
        kwargs.setdefault("starts_at", clock.now() + timedelta(days=2))
        kwargs.setdefault("title", "Yoga cơ bản")
        kwargs.setdefault("duration_minutes", 60)
        kwargs.setdefault("capacity", 10)
        kwargs.setdefault("credit_cost", 1)
        return StudioClass.objects.create(**kwargs)

    return make


@pytest.fixture
def grant_credits(db):
    from django.db import transaction

    from billing import credits

    def grant(user, amount):
        with transaction.atomic():
            credits.apply(user.id, amount, "purchase", "test")

    return grant
