import re
from datetime import timedelta

import pytest
from django.core import mail

from accounts.services import issue_token
from core import clock

pytestmark = pytest.mark.django_db

REGISTER = {"email": "Lan@Example.com", "password": "secret-pass-1", "fullName": "Nguyễn Lan"}


def register(api, **overrides):
    return api.post("/api/auth/register", {**REGISTER, **overrides}, format="json")


def test_register_creates_member_and_sends_welcome(api):
    resp = register(api)
    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "lan@example.com"
    assert body["role"] == "member"
    assert body["fullName"] == "Nguyễn Lan"
    assert [m.subject for m in mail.outbox] == ["Chào mừng đến Studio"]
    assert mail.outbox[0].to == ["lan@example.com"]


def test_register_email_unique_case_insensitive(api):
    register(api)
    resp = register(api, email="LAN@example.COM")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "EMAIL_TAKEN"


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"password": "short"}, "password"),
        ({"email": "bad"}, "email"),
        ({"fullName": ""}, "fullName"),
    ],
)
def test_register_validation(api, overrides, field):
    resp = register(api, **overrides)
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert field in error["fields"]


def test_login_me_logout(api):
    register(api)
    resp = api.post(
        "/api/auth/login", {"email": "lan@example.com", "password": "secret-pass-1"}, format="json"
    )
    assert resp.status_code == 200
    token = resp.json()["token"]
    assert resp.json()["user"]["role"] == "member"
    api.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    assert api.get("/api/me").json()["email"] == "lan@example.com"
    assert api.post("/api/auth/logout").status_code == 200
    resp = api.get("/api/me")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_login_wrong_credentials(api):
    register(api)
    for email, pw in [("lan@example.com", "wrong-password"), ("nobody@example.com", "x")]:
        resp = api.post("/api/auth/login", {"email": email, "password": pw}, format="json")
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_me_requires_auth(api):
    assert api.get("/api/me").status_code == 401
    api.credentials(HTTP_AUTHORIZATION="Bearer garbage")
    assert api.get("/api/me").status_code == 401


def test_admin_seeded_by_migration(api, settings):
    resp = api.post(
        "/api/auth/login",
        {"email": settings.ADMIN_EMAIL, "password": settings.ADMIN_PASSWORD},
        format="json",
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["role"] == "admin"


def _link_token(message):
    match = re.search(r"/reset-password\?token=([\w-]+)", message.body)
    assert match, message.body
    return match.group(1)


def test_password_reset_flow(api, make_user, settings, set_now):
    user = make_user(email="a@example.com")
    old_token = issue_token(user)
    assert api.post("/api/auth/password-reset", {"email": "a@example.com"}).status_code == 202
    assert api.post("/api/auth/password-reset", {"email": "x@example.com"}).status_code == 202
    assert [m.subject for m in mail.outbox] == ["Đặt lại mật khẩu"]
    assert f"{settings.APP_BASE_URL}/reset-password?token=" in mail.outbox[0].body
    token = _link_token(mail.outbox[0])
    confirm = {"token": token, "newPassword": "brand-new-pass"}
    assert api.post("/api/auth/password-reset/confirm", confirm, format="json").status_code == 200
    resp = api.post("/api/auth/password-reset/confirm", confirm, format="json")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_TOKEN"
    login = {"email": "a@example.com", "password": "brand-new-pass"}
    assert api.post("/api/auth/login", login, format="json").status_code == 200
    resp = api.get("/api/me", HTTP_AUTHORIZATION=f"Bearer {old_token}")
    assert resp.status_code == 401


def test_password_reset_expires_after_60_minutes(api, make_user, set_now):
    make_user(email="a@example.com")
    start = clock.now()
    set_now(start)
    api.post("/api/auth/password-reset", {"email": "a@example.com"})
    token = _link_token(mail.outbox[0])
    set_now(start + timedelta(minutes=61))
    resp = api.post(
        "/api/auth/password-reset/confirm",
        {"token": token, "newPassword": "brand-new-pass"},
        format="json",
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "INVALID_TOKEN"


def test_admin_creates_instructor_with_invite(auth, api, set_now):
    admin = auth("admin")
    start = clock.now()
    set_now(start)
    resp = admin.post(
        "/api/admin/instructors", {"email": "Coach@Example.com", "fullName": "Coach"}, format="json"
    )
    assert resp.status_code == 201
    assert resp.json()["role"] == "instructor"
    assert [m.subject for m in mail.outbox] == ["Lời mời giảng dạy"]
    assert admin.get("/api/admin/instructors").json()[0]["email"] == "coach@example.com"
    resp = admin.post(
        "/api/admin/instructors", {"email": "coach@example.com", "fullName": "C"}, format="json"
    )
    assert resp.status_code == 409
    set_now(start + timedelta(hours=71))
    token = _link_token(mail.outbox[0])
    confirm = {"token": token, "newPassword": "coach-password"}
    assert api.post("/api/auth/password-reset/confirm", confirm, format="json").status_code == 200
    login = {"email": "coach@example.com", "password": "coach-password"}
    assert api.post("/api/auth/login", login, format="json").json()["user"]["role"] == "instructor"


def test_admin_endpoints_forbidden_for_other_roles(auth, api):
    assert api.get("/api/admin/instructors").status_code == 401
    for role in ("member", "instructor"):
        resp = auth(role).get("/api/admin/instructors")
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "FORBIDDEN"


def test_plain_text_email_is_not_html_escaped(api):
    assert register(api, fullName="Mai & O'Neil <3").status_code == 201
    assert "Mai & O'Neil <3" in mail.outbox[0].body


def test_html_email_escapes_user_data(api):
    name = '<a href="https://evil.example">x</a>'
    assert register(api, fullName=name).status_code == 201
    html = mail.outbox[0].alternatives[0][0]
    assert '<a href="https://evil.example">' not in html
    assert "&lt;a href=" in html
    assert name in mail.outbox[0].body
