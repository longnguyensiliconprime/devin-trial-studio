import pytest

from accounts.models import User

pytestmark = pytest.mark.django_db


def test_register_page_creates_member_and_logs_in(client):
    page = client.get("/register")
    for testid in ["input-email", "input-password", "input-fullname", "btn-submit"]:
        assert f'data-testid="{testid}"' in page.content.decode()
    resp = client.post(
        "/register",
        {"email": "m@example.com", "password": "long-enough-pw", "fullName": "Mai"},
        follow=True,
    )
    assert resp.status_code == 200
    assert User.objects.get(email="m@example.com").role == "member"
    assert 'data-testid="toast-success"' in resp.content.decode()


def test_register_page_shows_error(client):
    resp = client.post("/register", {"email": "m@example.com", "password": "x", "fullName": "M"})
    assert 'data-testid="error-message"' in resp.content.decode()


def test_login_page_error_and_success(client, make_user):
    make_user(email="u@example.com", password="password-123")
    resp = client.post("/login", {"email": "u@example.com", "password": "nope"})
    assert 'data-testid="error-message"' in resp.content.decode()
    resp = client.post("/login", {"email": "u@example.com", "password": "password-123"})
    assert resp.status_code == 302


def test_login_ignores_external_next(client, make_user):
    make_user(email="u@example.com", password="password-123")
    creds = {"email": "u@example.com", "password": "password-123"}
    resp = client.post("/login?next=https://evil.example/x", creds)
    assert resp.status_code == 302
    assert "evil.example" not in resp["Location"]
    client.logout()
    assert client.post("/login?next=/somewhere", creds)["Location"] == "/somewhere"
