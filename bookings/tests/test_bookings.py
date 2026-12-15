import threading
from datetime import timedelta

import pytest
from django.core import mail
from django.db import connection

from billing import credits
from bookings import services
from bookings.models import Booking
from core import clock
from core.errors import ApiError

pytestmark = pytest.mark.django_db


def test_book_deducts_and_emails(auth, make_class, grant_credits):
    member = auth("member")
    c = make_class(credit_cost=2)
    grant_credits(member.user, 5)
    mail.outbox.clear()
    resp = member.post(f"/api/classes/{c.id}/bookings")
    assert resp.status_code == 201
    assert resp.json()["status"] == "booked"
    assert resp.json()["class"]["spotsLeft"] == 9
    assert credits.balance(member.user.id) == 3
    assert [m.subject for m in mail.outbox] == ["Xác nhận đặt lớp"]
    ledger = member.get("/api/me/credits").json()["ledger"]
    assert ledger[0]["delta"] == -2 and ledger[0]["reason"] == "booking"
    assert [b["classId"] for b in member.get("/api/me/bookings").json()] == [c.id]


@pytest.mark.parametrize(
    "setup,status,code",
    [
        ("full", 409, "CLASS_FULL"),
        ("booked", 409, "ALREADY_BOOKED"),
        ("started", 409, "CLASS_STARTED"),
        ("cancelled", 409, "CLASS_CANCELLED"),
        ("broke", 402, "INSUFFICIENT_CREDITS"),
    ],
)
def test_booking_errors(auth, make_user, make_class, grant_credits, setup, status, code):
    member = auth("member")
    grant_credits(member.user, 0 if setup == "broke" else 5)
    c = make_class(capacity=1)
    if setup == "full":
        other = make_user("member")
        grant_credits(other, 1)
        services.book(other, c.id)
    elif setup == "booked":
        services.book(member.user, c.id)
    elif setup == "started":
        c.starts_at = clock.now() - timedelta(minutes=1)
        c.save()
    elif setup == "cancelled":
        services.cancel_class(c.id)
    resp = member.post(f"/api/classes/{c.id}/bookings")
    assert resp.status_code == status
    assert resp.json()["error"]["code"] == code


def test_booking_needs_member(auth, make_class):
    c = make_class()
    assert auth("admin").post(f"/api/classes/{c.id}/bookings").status_code == 403
    assert auth("member").post("/api/classes/999999/bookings").status_code == 404


def test_cancel_refunds_and_allows_rebooking(auth, make_class, grant_credits):
    member = auth("member")
    c = make_class(credit_cost=2)
    grant_credits(member.user, 2)
    booking_id = member.post(f"/api/classes/{c.id}/bookings").json()["id"]
    mail.outbox.clear()
    resp = member.delete(f"/api/bookings/{booking_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    assert credits.balance(member.user.id) == 2
    assert [m.subject for m in mail.outbox] == ["Đã hủy đặt lớp"]
    assert member.delete(f"/api/bookings/{booking_id}").status_code == 409
    assert member.post(f"/api/classes/{c.id}/bookings").status_code == 201


def test_cancel_after_start_and_other_member(auth, make_class, grant_credits, set_now):
    member = auth("member")
    c = make_class()
    grant_credits(member.user, 1)
    booking_id = member.post(f"/api/classes/{c.id}/bookings").json()["id"]
    assert auth("member").delete(f"/api/bookings/{booking_id}").status_code == 404
    set_now(c.starts_at)
    resp = member.delete(f"/api/bookings/{booking_id}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "CLASS_STARTED"
    assert credits.balance(member.user.id) == 0


def _race(fn, args_list):
    barrier = threading.Barrier(len(args_list))
    results = []

    def run(args):
        barrier.wait()
        try:
            fn(*args)
            results.append("ok")
        except ApiError as exc:
            results.append(exc.code)
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(a,)) for a in args_list]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


@pytest.mark.django_db(transaction=True)
def test_race_for_last_spot(make_user, make_class, grant_credits):
    c = make_class(capacity=1)
    members = [make_user("member") for _ in range(8)]
    for m in members:
        grant_credits(m, 1)
    results = _race(services.book, [(m, c.id) for m in members])
    assert results.count("ok") == 1
    assert set(results) - {"ok"} == {"CLASS_FULL"}
    assert Booking.objects.filter(status="booked").count() == 1
    assert sum(credits.balance(m.id) for m in members) == 7


@pytest.mark.django_db(transaction=True)
def test_parallel_bookings_never_overdraw(make_user, make_class, grant_credits):
    member = make_user("member")
    grant_credits(member, 3)
    classes = [make_class(credit_cost=2) for _ in range(6)]
    results = _race(services.book, [(member, c.id) for c in classes])
    assert results.count("ok") == 1
    assert credits.balance(member.id) == 1
    assert Booking.objects.filter(user=member, status="booked").count() == 1
