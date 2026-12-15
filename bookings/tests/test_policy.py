from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail

from billing import credits
from bookings.jobs import expire_waitlist_offers, mark_unmarked_attended, send_suspension_emails
from bookings.models import Booking, MemberSuspension, WaitlistEntry
from core import clock

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 4, 1, 0, 0, tzinfo=UTC)


def subjects():
    return [m.subject for m in mail.outbox]


def book(client, c):
    return client.post(f"/api/classes/{c.id}/bookings")


def mark(client, c, booking_id, status):
    return client.put(
        f"/api/instructor/classes/{c.id}/attendance",
        {"bookingId": booking_id, "status": status},
    )


def test_cancel_twenty_four_hours_or_more_refunds_in_full(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    member = auth("member")
    c = make_class(starts_at=NOW + timedelta(hours=24), credit_cost=2)
    grant_credits(member.user, 2)
    booking_id = book(member, c).json()["id"]

    resp = member.delete(f"/api/bookings/{booking_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    assert resp.json()["refundedCredits"] == 2
    assert credits.balance(member.user.id) == 2
    mine = member.get("/api/me/bookings").json()[0]
    assert mine["status"] == "cancelled"
    assert mine["refundedCredits"] == 2


def test_cancel_two_to_twenty_four_hours_refunds_half_rounded_down(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    member = auth("member")
    c = make_class(starts_at=NOW + timedelta(hours=12), credit_cost=3)
    grant_credits(member.user, 3)
    booking_id = book(member, c).json()["id"]

    resp = member.delete(f"/api/bookings/{booking_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "late_cancelled"
    assert resp.json()["refundedCredits"] == 1
    assert credits.balance(member.user.id) == 1
    assert "1/3 buổi" in mail.outbox[-1].body


def test_half_refund_rounds_down_to_zero_for_one_credit(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    member = auth("member")
    c = make_class(starts_at=NOW + timedelta(hours=12), credit_cost=1)
    grant_credits(member.user, 1)
    booking_id = book(member, c).json()["id"]
    mail.outbox.clear()

    resp = member.delete(f"/api/bookings/{booking_id}")
    assert resp.status_code == 200
    assert resp.json()["refundedCredits"] == 0
    assert credits.balance(member.user.id) == 0
    assert "0/1 buổi" in mail.outbox[0].body
    assert "2 giờ" not in mail.outbox[0].body


def test_late_cancel_has_no_refund_and_creates_waitlist_offer(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    owner = auth("member")
    waiting = auth("member", email="waiting@example.com")
    c = make_class(starts_at=NOW + timedelta(hours=1, minutes=59), capacity=1)
    grant_credits(owner.user, 1)
    grant_credits(waiting.user, 1)
    booking_id = book(owner, c).json()["id"]
    entry_id = waiting.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    mail.outbox.clear()

    resp = owner.delete(f"/api/bookings/{booking_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "late_cancelled"
    assert resp.json()["refundedCredits"] == 0
    assert credits.balance(owner.user.id) == 0
    entry = WaitlistEntry.objects.get(pk=entry_id)
    assert entry.status == "waiting"
    assert entry.offered_at == NOW
    assert entry.offer_expires_at == NOW + timedelta(minutes=30)
    assert credits.balance(waiting.user.id) == 1
    assert "2 giờ" in mail.outbox[0].body
    assert mail.outbox[1].subject == "Có chỗ trống — xác nhận trong 30 phút"
    assert owner.get("/api/me/bookings").json()[0]["status"] == "late_cancelled"


def test_cancel_more_than_two_hours_before_start_auto_promotes_waitlist(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    owner = auth("member")
    waiting = auth("member", email="waiting@example.com")
    c = make_class(starts_at=NOW + timedelta(hours=2, minutes=1), capacity=1)
    grant_credits(owner.user, 1)
    grant_credits(waiting.user, 1)
    booking_id = book(owner, c).json()["id"]
    entry_id = waiting.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]

    assert owner.delete(f"/api/bookings/{booking_id}").status_code == 200
    entry = WaitlistEntry.objects.get(pk=entry_id)
    assert entry.status == "promoted"
    assert entry.booking.user_id == waiting.user.id
    assert entry.offered_at is None
    assert credits.balance(waiting.user.id) == 0


def test_exactly_two_hours_gets_half_refund_and_offer(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    owner = auth("member")
    waiting = auth("member", email="boundary@example.com")
    c = make_class(starts_at=NOW + timedelta(hours=2), capacity=1, credit_cost=3)
    grant_credits(owner.user, 3)
    grant_credits(waiting.user, 3)
    booking_id = book(owner, c).json()["id"]
    entry_id = waiting.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]

    resp = owner.delete(f"/api/bookings/{booking_id}")
    assert resp.status_code == 200
    assert resp.json()["refundedCredits"] == 1
    entry = WaitlistEntry.objects.get(pk=entry_id)
    assert entry.status == "waiting"
    assert entry.offer_expires_at == NOW + timedelta(minutes=30)


def test_multiple_held_offers_are_counted_once_in_spots_left(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    owner = auth("member")
    first = auth("member", email="multi-first@example.com")
    second = auth("member", email="multi-second@example.com")
    c = make_class(starts_at=NOW + timedelta(minutes=90), capacity=1)
    for client in (owner, first, second):
        grant_credits(client.user, 1)
    book(owner, c)
    first.post(f"/api/classes/{c.id}/waitlist")
    second.post(f"/api/classes/{c.id}/waitlist")

    resp = auth("admin").patch(f"/api/admin/classes/{c.id}", {"capacity": 4})
    assert resp.status_code == 200
    assert resp.json()["spotsLeft"] == 1
    assert owner.get(f"/api/classes/{c.id}").json()["spotsLeft"] == 1


def test_waitlist_offer_expiry_rotates_and_late_accept_fails(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    owner = auth("member")
    first = auth("member", email="first@example.com")
    second = auth("member", email="second@example.com")
    outsider = auth("member", email="outsider@example.com")
    c = make_class(starts_at=NOW + timedelta(hours=1, minutes=30), capacity=1)
    for client in (owner, first, second, outsider):
        grant_credits(client.user, 1)
    booking_id = book(owner, c).json()["id"]
    first_entry_id = first.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    second_entry_id = second.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    owner.delete(f"/api/bookings/{booking_id}")

    resp = book(outsider, c)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CLASS_FULL"
    assert outsider.get(f"/api/classes/{c.id}").json()["spotsLeft"] == 0

    set_now(NOW + timedelta(minutes=31))
    assert expire_waitlist_offers() == 1
    first_entry = WaitlistEntry.objects.get(pk=first_entry_id)
    assert first_entry.status == "closed"
    assert first_entry.offer_expired_at == NOW + timedelta(minutes=31)
    second_entry = WaitlistEntry.objects.get(pk=second_entry_id)
    assert second_entry.status == "waiting"
    assert second_entry.offer_expires_at == NOW + timedelta(minutes=61)

    resp = first.post(f"/api/waitlist/{first_entry_id}/accept")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "OFFER_EXPIRED"
    resp = second.post(f"/api/waitlist/{second_entry_id}/accept")
    assert resp.status_code == 200
    assert resp.json()["status"] == "booked"
    assert credits.balance(second.user.id) == 0
    second_entry.refresh_from_db()
    assert second_entry.status == "promoted"
    assert second_entry.booking.user_id == second.user.id
    assert subjects().count("Có chỗ trống — xác nhận trong 30 phút") == 2


def offer_setup(auth, make_class, grant_credits):
    owner = auth("member")
    first = auth("member", email=f"first-{owner.user.id}@example.com")
    second = auth("member", email=f"second-{owner.user.id}@example.com")
    c = make_class(starts_at=NOW + timedelta(minutes=90), capacity=1)
    for client in (owner, first, second):
        grant_credits(client.user, 1)
    booking_id = book(owner, c).json()["id"]
    first_entry_id = first.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    second_entry_id = second.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    owner.delete(f"/api/bookings/{booking_id}")
    return c, first_entry_id, second_entry_id, first, second


def test_expired_offer_rotation_stays_an_offer_after_postponement(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    c, first_entry_id, second_entry_id, first, second = offer_setup(
        auth, make_class, grant_credits
    )
    new_start = NOW + timedelta(hours=4)
    resp = auth("admin").patch(f"/api/admin/classes/{c.id}", {"startsAt": new_start.isoformat()})
    assert resp.status_code == 200

    set_now(NOW + timedelta(minutes=31))
    assert expire_waitlist_offers() == 1
    assert WaitlistEntry.objects.get(pk=first_entry_id).status == "closed"
    second_entry = WaitlistEntry.objects.get(pk=second_entry_id)
    assert second_entry.status == "waiting"
    assert second_entry.offer_expires_at == NOW + timedelta(minutes=61)
    assert second_entry.booking is None
    assert credits.balance(second.user.id) == 1


def test_leaving_offer_rotation_stays_an_offer_after_postponement(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    c, first_entry_id, second_entry_id, first, second = offer_setup(
        auth, make_class, grant_credits
    )
    new_start = NOW + timedelta(hours=4)
    resp = auth("admin").patch(f"/api/admin/classes/{c.id}", {"startsAt": new_start.isoformat()})
    assert resp.status_code == 200

    assert first.delete(f"/api/waitlist/{first_entry_id}").status_code == 200
    second_entry = WaitlistEntry.objects.get(pk=second_entry_id)
    assert second_entry.status == "waiting"
    assert second_entry.offer_expires_at == NOW + timedelta(minutes=30)
    assert second_entry.booking is None
    assert credits.balance(second.user.id) == 1


def test_offer_acceptance_checks_credits_and_suspension_at_acceptance(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    owner = auth("member")
    waiting = auth("member", email="accept-checks@example.com")
    c = make_class(starts_at=NOW + timedelta(minutes=90), capacity=1)
    grant_credits(owner.user, 1)
    grant_credits(waiting.user, 1)
    owner_booking_id = book(owner, c).json()["id"]
    entry_id = waiting.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    owner.delete(f"/api/bookings/{owner_booking_id}")

    other = make_class(starts_at=NOW + timedelta(days=2))
    assert book(waiting, other).status_code == 201
    resp = waiting.post(f"/api/waitlist/{entry_id}/accept")
    assert resp.status_code == 402
    assert credits.balance(waiting.user.id) == 0

    grant_credits(waiting.user, 1)
    MemberSuspension.objects.create(
        user=waiting.user, starts_at=NOW, ends_at=NOW + timedelta(days=7)
    )
    resp = waiting.post(f"/api/waitlist/{entry_id}/accept")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "BOOKING_SUSPENDED"
    assert resp.json()["error"]["suspendedUntil"]
    assert credits.balance(waiting.user.id) == 1


def test_class_cancellation_still_refunds_in_full(auth, make_class, grant_credits, set_now):
    set_now(NOW)
    member = auth("member")
    c = make_class(starts_at=NOW + timedelta(hours=2), credit_cost=3)
    grant_credits(member.user, 3)
    book(member, c)

    resp = auth("admin").post(f"/api/admin/classes/{c.id}/cancel")
    assert resp.status_code == 200
    mine = member.get("/api/me/bookings").json()[0]
    assert mine["status"] == "cancelled"
    assert mine["refundedCredits"] == 3
    assert credits.balance(member.user.id) == 3


def test_attendance_window_permissions_and_marking(
    auth, make_user, make_class, grant_credits, set_now
):
    set_now(NOW)
    member = auth("member")
    c = make_class(starts_at=NOW + timedelta(minutes=30), duration_minutes=60)
    grant_credits(member.user, 1)
    booking_id = book(member, c).json()["id"]
    instructor = auth(user=c.instructor)

    resp = mark(instructor, c, booking_id, "attended")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "ATTENDANCE_WINDOW_CLOSED"

    set_now(c.starts_at - timedelta(minutes=15))
    assert mark(auth("member"), c, booking_id, "attended").status_code == 403
    other_class = make_class()
    assert mark(instructor, other_class, booking_id, "attended").status_code == 404
    resp = mark(instructor, c, booking_id, "attended")
    assert resp.status_code == 200
    assert resp.json()["status"] == "attended"
    assert resp.json()["attendanceMarkedAt"]
    assert mark(instructor, c, booking_id, "no_show").status_code == 409

    second = auth("member")
    grant_credits(second.user, 1)
    second_id = book(second, c).json()["id"]
    resp = mark(auth("admin"), c, second_id, "no_show")
    assert resp.status_code == 200
    assert resp.json()["status"] == "no_show"

    mine = member.get("/api/me/bookings").json()[0]
    assert mine["status"] == "attended"
    assert mine["refundedCredits"] == 0
    roster = instructor.get(f"/api/instructor/classes/{c.id}/roster").json()["roster"]
    assert [r["status"] for r in roster] == ["attended", "no_show"]
    assert instructor.get(f"/api/classes/{c.id}").json()["spotsLeft"] == c.capacity - 2

    set_now(c.ends_at + timedelta(hours=24))
    resp = mark(instructor, c, second_id, "attended")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "ATTENDANCE_WINDOW_CLOSED"


def test_unmarked_bookings_become_attended_job(auth, make_class, grant_credits, set_now):
    set_now(NOW)
    member = auth("member")
    c = make_class(starts_at=NOW + timedelta(hours=1), duration_minutes=60)
    grant_credits(member.user, 1)
    booking_id = book(member, c).json()["id"]

    set_now(c.ends_at + timedelta(hours=23, minutes=59))
    assert mark_unmarked_attended() == 0
    set_now(c.ends_at + timedelta(hours=24))
    assert mark_unmarked_attended() == 1
    booking = Booking.objects.get(pk=booking_id)
    assert booking.status == "attended"
    assert booking.attendance_marked_at == c.ends_at + timedelta(hours=24)
    assert mark_unmarked_attended() == 0


def no_show_one(client, c, booking_id):
    set = c.starts_at - timedelta(minutes=15)
    clock.set_override(set)
    resp = mark(client, c, booking_id, "no_show")
    assert resp.status_code == 200


def test_third_no_show_suspends_email_and_admin_lift(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    member = auth("member")
    grant_credits(member.user, 10)
    booking_ids = []
    classes = []
    for day in range(3):
        c = make_class(starts_at=NOW + timedelta(days=day, hours=2))
        classes.append(c)
        booking_ids.append(book(member, c).json()["id"])
    mail.outbox.clear()

    for i in range(2):
        instructor = auth(user=classes[i].instructor)
        no_show_one(instructor, classes[i], booking_ids[i])
        assert not MemberSuspension.objects.filter(user=member.user).exists()

    instructor = auth(user=classes[2].instructor)
    no_show_one(instructor, classes[2], booking_ids[2])
    suspension = MemberSuspension.objects.get(user=member.user)
    assert suspension.starts_at == classes[2].starts_at - timedelta(minutes=15)
    assert suspension.ends_at == suspension.starts_at + timedelta(days=7)
    assert subjects().count("Tài khoản tạm khóa đặt lớp") == 1

    target = make_class(starts_at=clock.now() + timedelta(days=10))
    resp = book(member, target)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "BOOKING_SUSPENDED"
    assert resp.json()["error"]["suspendedUntil"] == clock.iso(suspension.ends_at)

    admin = auth("admin")
    assert admin.delete(f"/api/admin/members/{member.user.id}/suspension").status_code == 200
    assert book(member, target).status_code == 201
    assert admin.delete(f"/api/admin/members/{member.user.id}/suspension").status_code == 404
    assert member.delete(f"/api/admin/members/{member.user.id}/suspension").status_code == 403
    assert subjects().count("Tài khoản tạm khóa đặt lớp") == 1


def test_voided_third_no_show_lifts_suspension(
    auth, make_class, grant_credits, set_now
):
    set_now(NOW)
    member = auth("member")
    grant_credits(member.user, 10)
    classes = []
    booking_ids = []
    for day in range(3):
        c = make_class(starts_at=NOW + timedelta(days=day, hours=2))
        classes.append(c)
        booking_ids.append(book(member, c).json()["id"])

    for i in range(3):
        no_show_one(auth(user=classes[i].instructor), classes[i], booking_ids[i])
    assert MemberSuspension.objects.filter(user=member.user).exists()

    resp = auth("admin").post(f"/api/admin/classes/{classes[2].id}/cancel")
    assert resp.status_code == 200
    assert not MemberSuspension.objects.filter(user=member.user).exists()


def test_no_show_window_is_rolling_30_days(auth, make_class, grant_credits, set_now):
    set_now(NOW)
    member = auth("member")
    grant_credits(member.user, 10)
    starts = [NOW + timedelta(days=days) for days in (1, 20, 32, 33)]
    classes = []
    booking_ids = []
    for start in starts:
        c = make_class(starts_at=start)
        classes.append(c)
        booking_ids.append(book(member, c).json()["id"])

    for i in range(3):
        no_show_one(auth(user=classes[i].instructor), classes[i], booking_ids[i])
    assert not MemberSuspension.objects.filter(user=member.user).exists()

    no_show_one(auth(user=classes[3].instructor), classes[3], booking_ids[3])
    assert MemberSuspension.objects.filter(user=member.user).exists()


def test_suspension_expires_after_seven_days(auth, make_class, grant_credits, set_now):
    set_now(NOW)
    member = auth("member")
    grant_credits(member.user, 1)
    ends_at = NOW + timedelta(days=7)
    MemberSuspension.objects.create(
        user=member.user, starts_at=NOW, ends_at=ends_at, email_sent_at=NOW
    )
    c = make_class(starts_at=NOW + timedelta(days=8))
    assert book(member, c).status_code == 409

    set_now(ends_at)
    assert book(member, c).status_code == 201


def test_waitlist_promotion_skips_suspended_members(
    auth, make_user, make_class, grant_credits, set_now
):
    set_now(NOW)
    c = make_class(capacity=1)
    owner = auth("member")
    suspended = auth("member", email="suspended@example.com")
    rich = auth("member", email="rich@example.com")
    for client in (owner, suspended, rich):
        grant_credits(client.user, 1)
    owner_booking_id = book(owner, c).json()["id"]
    suspended_entry_id = suspended.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    rich_entry_id = rich.post(f"/api/classes/{c.id}/waitlist").json()["entryId"]
    MemberSuspension.objects.create(
        user=suspended.user,
        starts_at=NOW - timedelta(days=1),
        ends_at=NOW + timedelta(days=6),
        email_sent_at=NOW - timedelta(days=1),
    )

    resp = owner.delete(f"/api/bookings/{owner_booking_id}")
    assert resp.status_code == 200
    assert WaitlistEntry.objects.get(pk=suspended_entry_id).status == "waiting"
    rich_entry = WaitlistEntry.objects.get(pk=rich_entry_id)
    assert rich_entry.status == "promoted"
    assert rich_entry.booking.user_id == rich.user.id


def test_suspension_email_job_retries_failed_send(
    auth, make_class, grant_credits, set_now, monkeypatch
):
    set_now(NOW)
    member = auth("member")
    suspension = MemberSuspension.objects.create(
        user=member.user, starts_at=NOW, ends_at=NOW + timedelta(days=7)
    )
    monkeypatch.setattr("bookings.services.send_email", lambda *a, **k: False)
    assert send_suspension_emails() == 0
    suspension.refresh_from_db()
    assert suspension.email_sent_at is None
    monkeypatch.undo()
    assert send_suspension_emails() == 1
    suspension.refresh_from_db()
    assert suspension.email_sent_at is not None
    assert send_suspension_emails() == 0
    assert subjects().count("Tài khoản tạm khóa đặt lớp") == 1
