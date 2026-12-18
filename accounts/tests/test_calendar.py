from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pytest
from django.core import mail

from accounts.models import CalendarToken
from bookings.models import Booking
from core import clock
from core.emails import SUBJECTS

ROTATE_URL = "/api/me/calendar-token"


def _rotate(client):
    response = client.post(ROTATE_URL)
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    return urlsplit(response.json()["url"]).path


@pytest.mark.parametrize("role, status", [("admin", 403), ("instructor", 403), ("member", 200)])
def test_calendar_rotation_permissions(auth, role, status):
    client = auth(role)
    assert client.post(ROTATE_URL).status_code == status
    assert CalendarToken.objects.filter(user=client.user).exists() == (role == "member")


@pytest.mark.parametrize("role", ["admin", "instructor", "member"])
def test_calendar_feed_uses_url_token_not_bearer_role(auth, role):
    feed_path = _rotate(auth("member"))
    client = auth(role)
    assert client.get(feed_path).status_code == 200
    assert client.get("/cal/not-a-calendar-token.ics").status_code == 404


def test_calendar_rotation_revokes_only_callers_url(auth, api):
    member = auth("member")
    old_path = _rotate(member)
    other_path = _rotate(auth("member"))
    assert api.post(ROTATE_URL).status_code == 401
    assert api.get(old_path).status_code == 200
    new_path = _rotate(member)
    assert new_path != old_path
    assert api.get(old_path).status_code == 404
    assert api.get(new_path).status_code == 200
    assert api.get(other_path).status_code == 200
    assert CalendarToken.objects.filter(user=member.user).count() == 1


def test_calendar_lists_only_members_uncancelled_bookings(auth, api, make_class, set_now):
    member = auth("member")
    other = auth("member")
    now = datetime(2027, 1, 9, 7, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))
    set_now(now)
    title = "Yoga, thở; kéo\\giãn\n" + "ệ" * 45
    c = make_class(title=title, starts_at=now + timedelta(days=2), duration_minutes=75)
    booking = Booking.objects.create(
        user=member.user, studio_class=c, credits_paid=1, created_at=now
    )
    Booking.objects.create(user=other.user, studio_class=c, credits_paid=1, created_at=now)
    attended = Booking.objects.create(
        user=member.user,
        studio_class=make_class(title="Attended class", starts_at=now - timedelta(days=1)),
        status=Booking.Status.ATTENDED,
        credits_paid=1,
        created_at=now - timedelta(days=2),
    )
    Booking.objects.create(
        user=member.user,
        studio_class=make_class(title="Cancelled class"),
        status=Booking.Status.CANCELLED,
        credits_paid=1,
        created_at=now,
    )

    response = api.get(_rotate(member))
    assert response.status_code == 200
    assert response["Content-Type"] == "text/calendar; charset=utf-8; method=PUBLISH"
    assert "no-store" in response["Cache-Control"]
    assert b"\r\n " in response.content
    assert all(len(line) <= 75 for line in response.content.split(b"\r\n"))
    unfolded = response.content.decode().replace("\r\n ", "")
    lines = unfolded.split("\r\n")
    assert lines[0] == "BEGIN:VCALENDAR"
    assert lines.count("METHOD:PUBLISH") == 1
    assert lines[-2:] == ["END:VCALENDAR", ""]
    assert lines.count("BEGIN:VEVENT") == lines.count("END:VEVENT") == 2
    assert f"UID:booking-{attended.pk}@studio.local" in lines
    assert (
        f"UID:booking-{booking.pk}@studio.local\r\n"
        "DTSTAMP:20270109T000000Z\r\n"
        "DTSTART:20270111T000000Z\r\n"
        "DTEND:20270111T011500Z\r\n"
        f"SUMMARY:Yoga\\, thở\\; kéo\\\\giãn\\n{'ệ' * 45}\r\n"
        "LOCATION:Studio\r\n"
    ) in unfolded
    assert api.get(_rotate(member)).content == response.content


def test_calendar_timestamp_advances_after_reschedule(
    auth, api, make_class, grant_credits, set_now
):
    member = auth("member")
    admin = auth("admin")
    now = datetime(2027, 1, 9, 7, tzinfo=ZoneInfo("Asia/Ho_Chi_Minh"))
    set_now(now)
    c = make_class()
    grant_credits(member.user, c.credit_cost)
    booking = member.post(f"/api/classes/{c.id}/bookings")
    assert booking.status_code == 201
    uid = f"UID:booking-{booking.json()['id']}@studio.local"
    feed_path = _rotate(member)
    initial = api.get(feed_path).content.decode().splitlines()
    assert {uid, "DTSTAMP:20270109T000000Z", "DTSTART:20270111T000000Z"} <= set(initial)

    set_now(now + timedelta(hours=1))
    new_start = c.starts_at + timedelta(hours=3)
    updated = admin.patch(f"/api/admin/classes/{c.id}", {"startsAt": new_start.isoformat()})
    assert updated.status_code == 200
    rescheduled = api.get(feed_path).content.decode().splitlines()
    assert {uid, "DTSTAMP:20270109T010000Z", "DTSTART:20270111T030000Z"} <= set(rescheduled)
    assert "DTSTAMP:20270109T000000Z" not in rescheduled


def _assert_confirmation_matches_feed(member, api, booking_id):
    [message] = [
        item
        for item in mail.outbox
        if item.subject == SUBJECTS["booking_confirmed"] and item.to == [member.user.email]
    ]
    [attachment] = [
        part for part in message.message().walk() if part.get_content_disposition() == "attachment"
    ]
    assert attachment.get_filename() == "booking.ics"
    assert attachment.get_content_type() == "text/calendar"
    assert attachment.get_param("method") == "PUBLISH"
    data = attachment.get_payload(decode=True).decode(attachment.get_content_charset())
    assert "METHOD:PUBLISH\r\n" in data
    assert data.count("BEGIN:VEVENT") == 1
    assert f"UID:booking-{booking_id}@studio.local\r\n" in data
    assert api.get(_rotate(member)).content == data.encode()


def test_booking_confirmation_attachment_matches_feed(
    auth, api, make_class, grant_credits, set_now
):
    set_now(clock.now())
    member = auth("member")
    c = make_class()
    grant_credits(member.user, c.credit_cost)
    response = member.post(f"/api/classes/{c.id}/bookings")
    assert response.status_code == 201
    _assert_confirmation_matches_feed(member, api, response.json()["id"])

    assert member.delete(f"/api/bookings/{response.json()['id']}").status_code == 200
    assert not mail.outbox[-1].attachments
    assert b"BEGIN:VEVENT" not in api.get(_rotate(member)).content


@pytest.mark.parametrize("accept_offer", [False, True])
def test_waitlist_confirmation_attachment_matches_feed(
    auth, api, make_class, grant_credits, set_now, accept_offer
):
    set_now(clock.now())
    owner = auth("member")
    waiting = auth("member")
    starts_in = timedelta(hours=1) if accept_offer else timedelta(days=2)
    c = make_class(capacity=1, starts_at=clock.now() + starts_in)
    grant_credits(owner.user, c.credit_cost)
    grant_credits(waiting.user, c.credit_cost)
    response = owner.post(f"/api/classes/{c.id}/bookings")
    assert response.status_code == 201
    response_wait = waiting.post(f"/api/classes/{c.id}/waitlist")
    assert response_wait.status_code == 201
    assert owner.delete(f"/api/bookings/{response.json()['id']}").status_code == 200
    if accept_offer:
        entry_id = response_wait.json()["entryId"]
        assert waiting.post(f"/api/waitlist/{entry_id}/accept").status_code == 200
    booking = Booking.objects.get(user=waiting.user, studio_class=c)
    _assert_confirmation_matches_feed(waiting, api, booking.id)
