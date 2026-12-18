from datetime import UTC, datetime, timedelta

import pytest

from billing import credits
from core import clock

pytestmark = pytest.mark.django_db


def book(member, c, grant_credits):
    grant_credits(member.user, c.credit_cost)
    response = member.post(f"/api/classes/{c.id}/bookings")
    assert response.status_code == 201
    return response.json()["id"]


@pytest.mark.parametrize("role,expected", [("admin", 403), ("instructor", 403), ("member", 200)])
def test_cancel_authorization(auth, make_class, grant_credits, role, expected):
    owner = auth("member")
    booking_id = book(owner, make_class(), grant_credits)
    client = owner if role == "member" else auth(role)
    assert client.delete(f"/api/bookings/{booking_id}").status_code == expected


@pytest.mark.parametrize(
    "shift,elapsed,expected",
    [
        (61, timedelta(hours=48, seconds=-1), 3),
        (-61, timedelta(hours=48, seconds=-1), 3),
        (61, timedelta(hours=48), 0),
        (60, timedelta(hours=47), 1),
        (-60, timedelta(hours=47), 1),
    ],
)
def test_grace_threshold_and_deadline(
    auth,
    make_class,
    grant_credits,
    set_now,
    shift,
    elapsed,
    expected,
):
    now = datetime(2030, 3, 14, 0, tzinfo=UTC)
    set_now(now)
    member, admin = auth("member"), auth("admin")
    new_start = now + timedelta(hours=49)
    c = make_class(starts_at=new_start - timedelta(minutes=shift), credit_cost=3)
    booking_id = book(member, c, grant_credits)
    response = admin.patch(f"/api/admin/classes/{c.id}", {"startsAt": clock.iso(new_start)})
    assert response.status_code == 200

    set_now(now + elapsed)
    response = member.delete(f"/api/bookings/{booking_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["refundedCredits"] == expected
    assert data["status"] == ("cancelled" if expected == 3 else "late_cancelled")
    if expected == 3:
        assert data["refundReason"] == "SCHEDULE_CHANGED"
    else:
        assert "refundReason" not in data
    assert credits.balance(member.user.id) == expected


@pytest.mark.parametrize("offer", [False, True])
def test_waitlisted_member_keeps_grace_when_they_get_a_booking(
    auth,
    make_class,
    grant_credits,
    set_now,
    offer,
):
    now = datetime(2030, 3, 14, 0, tzinfo=UTC)
    set_now(now)
    owner, waiting, admin = auth("member"), auth("member"), auth("admin")
    starts = now + timedelta(hours=1 if offer else 6)
    c = make_class(starts_at=starts + timedelta(hours=3), capacity=1, credit_cost=3)
    booking_id = book(owner, c, grant_credits)
    grant_credits(waiting.user, 3)
    entry = waiting.post(f"/api/classes/{c.id}/waitlist")
    assert entry.status_code == 201
    assert (
        admin.patch(
            f"/api/admin/classes/{c.id}",
            {"startsAt": clock.iso(starts)},
        ).status_code
        == 200
    )
    assert owner.delete(f"/api/bookings/{booking_id}").status_code == 200
    if offer:
        accepted = waiting.post(f"/api/waitlist/{entry.json()['entryId']}/accept")
        assert accepted.status_code == 200

    (waiting_booking,) = waiting.get("/api/me/bookings").json()
    result = waiting.delete(f"/api/bookings/{waiting_booking['id']}")
    assert result.status_code == 200
    assert result.json()["refundedCredits"] == 3
    assert result.json()["refundReason"] == "SCHEDULE_CHANGED"
    assert credits.balance(waiting.user.id) == 3


def test_booking_by_member_not_on_class_at_edit_does_not_receive_grace(
    auth,
    make_class,
    grant_credits,
    set_now,
):
    now = clock.now()
    set_now(now)
    c = make_class(starts_at=now + timedelta(hours=4), credit_cost=3)
    admin, member = auth("admin"), auth("member")
    response = admin.patch(
        f"/api/admin/classes/{c.id}",
        {"startsAt": clock.iso(now + timedelta(hours=1))},
    )
    assert response.status_code == 200
    booking_id = book(member, c, grant_credits)
    response = member.delete(f"/api/bookings/{booking_id}")
    assert response.status_code == 200
    assert response.json()["refundedCredits"] == 0
    assert "refundReason" not in response.json()
