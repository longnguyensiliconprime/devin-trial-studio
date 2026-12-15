from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail
from django.core.management import call_command

from bookings import services
from bookings.jobs import send_reminders
from core.jobs import run_due_jobs

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 3, 13, 0, 0, tzinfo=UTC)  # 07:00 in Asia/Ho_Chi_Minh


@pytest.fixture
def booked(make_user, make_class, grant_credits, set_now):
    set_now(NOW)
    member = make_user(email="m@example.com")
    grant_credits(member, 5)

    def book(starts_in):
        c = make_class(starts_at=NOW + starts_in)
        b = services.book(member, c.id)
        mail.outbox.clear()
        return b

    return book


def reminders():
    return [m for m in mail.outbox if m.subject == "Nhắc lịch: lớp học ngày mai"]


def test_reminder_sent_once_with_vietnamese_time(booked):
    booked(timedelta(hours=24, minutes=3))
    assert send_reminders() == 1
    assert send_reminders() == 0
    assert run_due_jobs() == 0
    (msg,) = reminders()
    assert msg.to == ["m@example.com"]
    assert "Thứ Bảy, 14/03/2026 lúc 07:03" in msg.body
    html = msg.alternatives[0][0]
    assert "Thứ Bảy, 14/03/2026 lúc 07:03" in html


@pytest.mark.parametrize(
    "starts_in", [timedelta(hours=23, minutes=54), timedelta(hours=24, minutes=6)]
)
def test_reminder_outside_window(booked, starts_in):
    booked(starts_in)
    assert send_reminders() == 0
    assert reminders() == []


def test_no_reminder_for_cancelled_booking_or_class(booked):
    b1 = booked(timedelta(hours=24))
    services.cancel_booking(b1.user, b1.id)
    b2 = booked(timedelta(hours=24))
    services.cancel_class(b2.studio_class_id)
    mail.outbox.clear()
    assert send_reminders() == 0
    assert reminders() == []


def test_reminder_retried_when_smtp_fails(booked, monkeypatch):
    booked(timedelta(hours=24))
    monkeypatch.setattr("bookings.jobs.send_email", lambda *a, **k: False)
    assert send_reminders() == 0
    monkeypatch.undo()
    assert send_reminders() == 1


def test_jobs_endpoint_runs_reminders(booked, client):
    booked(timedelta(hours=24))
    assert client.post("/__test/jobs/run").json() == {"ran": 1}
    assert len(reminders()) == 1


def test_run_worker_once(booked, monkeypatch):
    # The worker refreshes DB connections between runs; that would close the test transaction.
    monkeypatch.setattr("core.management.commands.run_worker.close_old_connections", lambda: None)
    booked(timedelta(hours=24))
    call_command("run_worker", "--once")
    assert len(reminders()) == 1
