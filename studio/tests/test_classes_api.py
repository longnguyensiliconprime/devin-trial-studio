from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail

from billing import credits
from bookings import services as bookings
from studio.models import StudioClass

pytestmark = pytest.mark.django_db


def payload(instructor, **overrides):
    data = {
        "title": "Yoga sáng",
        "description": "Nhẹ nhàng",
        "instructorId": instructor.id,
        "startsAt": "2030-03-14T07:00:00+07:00",
        "durationMinutes": 60,
        "capacity": 12,
        "creditCost": 2,
    }
    return {**data, **overrides}


def test_admin_crud(auth, make_user):
    admin = auth("admin")
    coach = make_user("instructor")
    resp = admin.post("/api/admin/classes", payload(coach))
    assert resp.status_code == 201
    body = resp.json()
    assert body["startsAt"] == "2030-03-14T07:00:00+07:00"
    assert body["spotsLeft"] == 12
    assert body["status"] == "scheduled"
    cid = body["id"]
    resp = admin.patch(f"/api/admin/classes/{cid}", {"capacity": 5, "title": "Yoga trưa"})
    assert resp.json()["capacity"] == 5 and resp.json()["title"] == "Yoga trưa"
    assert admin.get(f"/api/admin/classes/{cid}").status_code == 200
    assert len(admin.get("/api/admin/classes").json()) == 1
    assert admin.delete(f"/api/admin/classes/{cid}").status_code == 200
    assert admin.get(f"/api/admin/classes/{cid}").status_code == 404


@pytest.mark.parametrize(
    "overrides,field",
    [
        ({"durationMinutes": 14}, "durationMinutes"),
        ({"durationMinutes": 241}, "durationMinutes"),
        ({"capacity": 0}, "capacity"),
        ({"capacity": 101}, "capacity"),
        ({"creditCost": 0}, "creditCost"),
        ({"startsAt": "soon"}, "startsAt"),
        ({"title": ""}, "title"),
    ],
)
def test_class_validation(auth, make_user, overrides, field):
    resp = auth("admin").post("/api/admin/classes", payload(make_user("instructor"), **overrides))
    assert resp.status_code == 422
    assert field in resp.json()["error"]["fields"]


def test_instructor_id_must_be_instructor(auth, make_user):
    resp = auth("admin").post("/api/admin/classes", payload(make_user("member")))
    assert resp.status_code == 422
    assert "instructorId" in resp.json()["error"]["fields"]


def test_admin_classes_need_admin(auth, api, make_user):
    assert api.get("/api/admin/classes").status_code == 401
    assert auth("member").get("/api/admin/classes").status_code == 403
    assert auth("instructor").post("/api/admin/classes", {}).status_code == 403


def test_public_listing_range_in_studio_timezone(api, make_class, set_now):
    set_now(datetime(2026, 3, 10, 3, 0, tzinfo=UTC))  # 10:00 in Vietnam
    early = make_class(title="early", starts_at=datetime(2026, 3, 12, 17, 30, tzinfo=UTC))
    make_class(title="late", starts_at=datetime(2026, 3, 16, 17, 30, tzinfo=UTC))
    make_class(title="past", starts_at=datetime(2026, 3, 9, 1, 0, tzinfo=UTC))
    resp = api.get("/api/classes?from=2026-03-13&to=2026-03-13")
    assert [c["title"] for c in resp.json()] == ["early"]  # 00:30 on 13/03 local
    assert resp.json()[0]["id"] == early.id
    titles = [c["title"] for c in api.get("/api/classes").json()]  # 10/03 .. 16/03
    assert titles == ["early"]
    titles = [c["title"] for c in api.get("/api/classes?from=2026-03-09&to=2026-03-17").json()]
    assert titles == ["past", "early", "late"]


def test_public_listing_validation(api):
    assert api.get("/api/classes?from=bad").status_code == 422
    assert api.get("/api/classes?from=2026-03-10&to=2026-03-01").status_code == 422


def test_delete_with_bookings_conflicts(auth, make_class, grant_credits):
    member = auth("member")
    c = make_class()
    grant_credits(member.user, 1)
    bookings.book(member.user, c.id)
    resp = auth("admin").delete(f"/api/admin/classes/{c.id}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CLASS_HAS_BOOKINGS"


def test_cancel_class_refunds_and_emails(auth, make_user, make_class, grant_credits):
    c = make_class(credit_cost=3)
    members = [make_user("member") for _ in range(2)]
    for m in members:
        grant_credits(m, 5)
        bookings.book(m, c.id)
    mail.outbox.clear()
    admin = auth("admin")
    resp = admin.post(f"/api/admin/classes/{c.id}/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    assert [credits.balance(m.id) for m in members] == [5, 5]
    assert sorted(m.to[0] for m in mail.outbox) == sorted(m.email for m in members)
    assert {m.subject for m in mail.outbox} == {"Lớp học đã bị hủy"}
    assert admin.post(f"/api/admin/classes/{c.id}/cancel").status_code == 409
    resp = admin.patch(f"/api/admin/classes/{c.id}", {"title": "x"})
    assert resp.json()["error"]["code"] == "CLASS_CANCELLED"


def test_capacity_cannot_drop_below_booked(auth, make_user, make_class, grant_credits):
    c = make_class(capacity=3)
    for _ in range(2):
        m = make_user("member")
        grant_credits(m, 1)
        bookings.book(m, c.id)
    resp = auth("admin").patch(f"/api/admin/classes/{c.id}", {"capacity": 1})
    assert resp.status_code == 422
    assert "capacity" in resp.json()["error"]["fields"]


def test_instructor_sees_only_own_classes_and_roster(auth, make_user, make_class, grant_credits):
    coach = auth("instructor")
    mine = make_class(instructor=coach.user)
    other = make_class()
    make_class(instructor=coach.user, starts_at=mine.starts_at - timedelta(days=5))
    member = make_user("member", full_name="Học viên A")
    grant_credits(member, 1)
    bookings.book(member, mine.id)
    resp = coach.get("/api/instructor/classes")
    assert [c["id"] for c in resp.json()] == [mine.id]
    roster = coach.get(f"/api/instructor/classes/{mine.id}/roster").json()["roster"]
    assert [r["fullName"] for r in roster] == ["Học viên A"]
    assert coach.get(f"/api/instructor/classes/{other.id}/roster").status_code == 404
    assert auth("member").get("/api/instructor/classes").status_code == 403


def test_spots_left_counts_active_bookings(api, make_user, make_class, grant_credits):
    c = make_class(capacity=2)
    m = make_user("member")
    grant_credits(m, 2)
    b = bookings.book(m, c.id)
    assert api.get(f"/api/classes/{c.id}").json()["spotsLeft"] == 1
    bookings.cancel_booking(m, b.id)
    assert api.get(f"/api/classes/{c.id}").json()["spotsLeft"] == 2
    assert StudioClass.objects.count() == 1
