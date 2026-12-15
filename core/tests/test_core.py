from datetime import UTC, datetime

import pytest
from django.utils import timezone

from accounts.models import User
from core import clock

pytestmark = pytest.mark.django_db


def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_unknown_api_path_uses_error_shape(client):
    resp = client.get("/api/nope")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.parametrize("path", ["/__test/reset", "/__test/clock", "/__test/jobs/run"])
def test_hooks_hidden_without_flag(client, settings, path):
    settings.TEST_HOOKS = False
    assert client.post(path, "{}", content_type="application/json").status_code == 404


def test_reset_recreates_admin(client, make_user, settings):
    make_user("member")
    resp = client.post("/__test/reset")
    assert resp.status_code == 200
    assert list(User.objects.values_list("email", "role")) == [(settings.ADMIN_EMAIL, "admin")]


def test_clock_override_roundtrip(client):
    resp = client.post(
        "/__test/clock", {"now": "2026-03-14T07:00:00+07:00"}, content_type="application/json"
    )
    assert resp.status_code == 200
    assert clock.now() == datetime(2026, 3, 14, 0, 0, tzinfo=UTC)
    assert clock.today().isoformat() == "2026-03-14"
    client.post("/__test/clock", {"now": None}, content_type="application/json")
    assert abs((clock.now() - timezone.now()).total_seconds()) < 5


def test_clock_rejects_naive_time(client):
    resp = client.post(
        "/__test/clock", {"now": "2026-03-14T07:00"}, content_type="application/json"
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "now" in resp.json()["error"]["fields"]


def test_clock_ignored_without_flag(settings, set_now):
    set_now(datetime(2020, 1, 1, tzinfo=UTC))
    settings.TEST_HOOKS = False
    assert clock.now().year >= 2025


def test_jobs_run(client):
    assert client.post("/__test/jobs/run").json() == {"ran": 0}


def test_format_vi():
    assert (
        clock.format_vi(datetime(2026, 3, 14, 0, 0, tzinfo=UTC)) == "Thứ Bảy, 14/03/2026 lúc 07:00"
    )
