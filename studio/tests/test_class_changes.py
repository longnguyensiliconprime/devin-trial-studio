from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from django.db import connections
from django.utils import timezone

from bookings.models import Booking, WaitlistEntry
from core import clock
from studio.models import StudioClass

pytestmark = pytest.mark.django_db


def class_payload(instructor, start):
    return {
        "title": "Yoga",
        "instructorId": instructor.id,
        "startsAt": start.isoformat(),
        "durationMinutes": 60,
        "capacity": 2,
        "creditCost": 1,
    }


@pytest.mark.parametrize(
    "role,create_status,update_status",
    [
        ("admin", 201, 200),
        ("instructor", 403, 403),
        ("member", 403, 403),
    ],
)
def test_admin_class_write_authorization(auth, make_class, role, create_status, update_status):
    c = make_class()
    client = auth(role)
    payload = class_payload(c.instructor, c.ends_at)
    assert client.post("/api/admin/classes", payload).status_code == create_status
    assert (
        client.patch(f"/api/admin/classes/{c.id}", {"title": "Yoga chiều"}).status_code
        == update_status
    )


def test_overlap_checks_both_boundaries_and_ignores_cancelled(auth, make_class):
    admin = auth("admin")
    c = make_class()
    for offset in (-59, 0, 59):
        payload = class_payload(c.instructor, c.starts_at + timedelta(minutes=offset))
        response = admin.post("/api/admin/classes", payload)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "INSTRUCTOR_CONFLICT"
    for offset in (-60, 60):
        payload = class_payload(c.instructor, c.starts_at + timedelta(minutes=offset))
        assert admin.post("/api/admin/classes", payload).status_code == 201

    c.status = StudioClass.Status.CANCELLED
    c.save(update_fields=["status"])
    assert (
        admin.post("/api/admin/classes", class_payload(c.instructor, c.starts_at)).status_code
        == 201
    )


def test_create_overlap_uses_elapsed_duration_across_spring_forward(auth, make_class):
    admin = auth("admin")
    new_york = ZoneInfo("America/New_York")
    c = make_class(starts_at=datetime(2030, 3, 10, 8, tzinfo=UTC))
    starts_at = datetime(2030, 3, 10, 1, 30, tzinfo=new_york)
    payload = class_payload(c.instructor, starts_at)
    with timezone.override(new_york):
        response = admin.post("/api/admin/classes", {**payload, "durationMinutes": 120})
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "INSTRUCTOR_CONFLICT"

        response = admin.post("/api/admin/classes", {**payload, "durationMinutes": 90})
        assert response.status_code == 201
        assert response.json()["endsAt"] == clock.iso(c.starts_at)


def test_update_checks_instructor_start_and_duration(auth, make_class):
    admin = auth("admin")
    c = make_class()
    next_class = make_class(instructor=c.instructor, starts_at=c.ends_at + timedelta(minutes=15))
    other = make_class(starts_at=c.starts_at)
    path = f"/api/admin/classes/{c.id}"
    for data in (
        {"instructorId": other.instructor_id},
        {"startsAt": next_class.starts_at.isoformat()},
        {"durationMinutes": 76},
    ):
        response = admin.patch(path, data)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "INSTRUCTOR_CONFLICT"
    assert admin.patch(path, {"durationMinutes": 75}).status_code == 200
    c.refresh_from_db()
    assert c.duration_minutes == 75
    assert c.ends_at == next_class.starts_at


@pytest.mark.django_db(transaction=True)
def test_simultaneous_creates_for_one_instructor_cannot_overlap(auth, make_user):
    clients = [auth("admin"), auth("admin")]
    payload = class_payload(make_user("instructor"), clock.now() + timedelta(days=1))
    barrier = Barrier(len(clients))

    def create(client):
        try:
            barrier.wait(timeout=10)
            return client.post("/api/admin/classes", payload).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(create, clients)) == [201, 409]


@pytest.mark.parametrize("move_start", [False, True])
def test_only_current_booked_and_waitlisted_members_get_old_and_new_details(
    auth,
    mailoutbox,
    make_class,
    make_user,
    move_start,
):
    admin = auth("admin")
    old_instructor = make_user("instructor", full_name="Giảng viên trước")
    new_instructor = make_user("instructor", full_name="Giảng viên sau")
    c = make_class(instructor=old_instructor)
    booked, cancelled, waiting, left = [make_user() for _ in range(4)]
    for user, status in [(booked, Booking.Status.BOOKED), (cancelled, Booking.Status.CANCELLED)]:
        Booking.objects.create(
            user=user, studio_class=c, status=status, credits_paid=1, created_at=clock.now()
        )
    for user, status in [
        (waiting, WaitlistEntry.Status.WAITING),
        (left, WaitlistEntry.Status.LEFT),
    ]:
        WaitlistEntry.objects.create(
            user=user, studio_class=c, status=status, created_at=clock.now()
        )

    path = f"/api/admin/classes/{c.id}"
    assert (
        admin.patch(path, {"title": "Tên lớp mới", "startsAt": c.starts_at.isoformat()}).status_code
        == 200
    )
    assert not mailoutbox
    new_start = c.starts_at + timedelta(hours=3)
    data = {"instructorId": new_instructor.id}
    if move_start:
        data["startsAt"] = new_start.isoformat()
    assert admin.patch(path, data).status_code == 200
    assert {tuple(message.to) for message in mailoutbox} == {(booked.email,), (waiting.email,)}
    assert len(mailoutbox) == 2
    for message in mailoutbox:
        assert message.subject == "Lớp học có thay đổi"
        assert f"{old_instructor.full_name} → {new_instructor.full_name}" in message.body
        if move_start:
            assert f"{clock.format_vi(c.starts_at)} → {clock.format_vi(new_start)}" in message.body
        else:
            assert "Bắt đầu:" not in message.body
            assert "hoàn lại toàn bộ" not in message.body


def test_duration_change_shows_new_end(auth, mailoutbox, make_class, make_user):
    c = make_class()
    Booking.objects.create(user=make_user(), studio_class=c, credits_paid=1, created_at=clock.now())
    assert (
        auth("admin")
        .patch(
            f"/api/admin/classes/{c.id}",
            {"durationMinutes": 45},
        )
        .status_code
        == 200
    )
    new_end = c.starts_at + timedelta(minutes=45)
    assert f"{clock.format_vi(c.ends_at)} → {clock.format_vi(new_end)}" in mailoutbox[0].body


@pytest.mark.parametrize("status", [Booking.Status.ATTENDED, Booking.Status.NO_SHOW])
def test_members_with_marked_attendance_get_reschedule_notice(
    auth, grant_credits, mailoutbox, make_class, set_now, status
):
    now = datetime(2030, 3, 14, tzinfo=UTC)
    set_now(now)
    admin, member = auth("admin"), auth("member")
    c = make_class(starts_at=now + timedelta(minutes=10))
    grant_credits(member.user, c.credit_cost)
    booking = member.post(f"/api/classes/{c.id}/bookings")
    assert booking.status_code == 201
    booking_id = booking.json()["id"]
    attendance = admin.put(
        f"/api/instructor/classes/{c.id}/attendance",
        {"bookingId": booking_id, "status": status},
    )
    assert attendance.status_code == 200
    mailoutbox.clear()

    new_start = c.starts_at + timedelta(hours=3)
    response = admin.patch(f"/api/admin/classes/{c.id}", {"startsAt": clock.iso(new_start)})
    assert response.status_code == 200
    (notice,) = mailoutbox
    assert notice.to == [member.user.email]
    assert notice.subject == "Lớp học có thay đổi"
    assert f"{clock.format_vi(c.starts_at)} → {clock.format_vi(new_start)}" in notice.body
    assert "hoàn lại toàn bộ" not in notice.body

    cancellation = member.delete(f"/api/bookings/{booking_id}")
    assert cancellation.status_code == 409
    assert cancellation.json()["error"]["code"] == "BOOKING_NOT_ACTIVE"
