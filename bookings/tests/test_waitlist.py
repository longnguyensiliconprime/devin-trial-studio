import threading
from datetime import timedelta

import pytest
from django.core import mail
from django.db import connection

from billing import credits
from billing.models import LedgerEntry
from bookings import services, waitlist
from bookings.jobs import close_started_waitlists
from bookings.models import Booking, WaitlistEntry
from core import clock
from core.errors import ApiError
from studio.models import StudioClass

pytestmark = pytest.mark.django_db


def fill_class(c, make_user, grant_credits):
    member = make_user("member")
    grant_credits(member, max(c.credit_cost, 1))
    booking = services.book(member, c.id)
    mail.outbox.clear()
    return member, booking


def join(client, c):
    return client.post(f"/api/classes/{c.id}/waitlist")


def subjects():
    return [m.subject for m in mail.outbox]


def test_join_full_class_positions_and_no_credits(auth, make_user, make_class, grant_credits):
    c = make_class(capacity=1)
    fill_class(c, make_user, grant_credits)
    first = auth("member")
    second = auth("member")

    resp = join(first, c)
    assert resp.status_code == 201
    assert resp.json()["position"] == 1
    entry_id = resp.json()["entryId"]
    resp = join(second, c)
    assert resp.status_code == 201
    assert resp.json()["position"] == 2
    assert resp.json()["classId"] == c.id
    assert resp.json()["class"]["spotsLeft"] == 0
    assert credits.balance(first.user.id) == credits.balance(second.user.id) == 0
    assert not LedgerEntry.objects.filter(user__in=[first.user, second.user]).exists()
    assert WaitlistEntry.objects.get(pk=entry_id).status == "waiting"


@pytest.mark.parametrize(
    "setup,code",
    [
        ("not_full", "CLASS_NOT_FULL"),
        ("booked", "ALREADY_BOOKED"),
        ("waitlisted", "ALREADY_WAITLISTED"),
        ("started", "CLASS_STARTED"),
        ("cancelled", "CLASS_CANCELLED"),
    ],
)
def test_join_errors(auth, make_user, make_class, grant_credits, setup, code):
    member = auth("member")
    c = make_class(capacity=1)
    if setup == "not_full":
        pass
    elif setup == "booked":
        grant_credits(member.user, 1)
        services.book(member.user, c.id)
    else:
        fill_class(c, make_user, grant_credits)
        if setup == "waitlisted":
            assert join(member, c).status_code == 201
        elif setup == "started":
            c.starts_at = clock.now() - timedelta(minutes=1)
            c.save()
        elif setup == "cancelled":
            services.cancel_class(c.id)
    resp = join(member, c)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == code


def test_join_role_and_unknown_class(auth, make_user, make_class, grant_credits):
    c = make_class(capacity=1)
    fill_class(c, make_user, grant_credits)
    assert auth("admin").post(f"/api/classes/{c.id}/waitlist").status_code == 403
    assert auth("member").post("/api/classes/999999/waitlist").status_code == 404


def test_leave_and_positions_move(auth, make_user, make_class, grant_credits):
    c = make_class(capacity=1)
    fill_class(c, make_user, grant_credits)
    first = auth("member")
    second = auth("member")
    first_id = join(first, c).json()["entryId"]
    join(second, c)

    resp = first.delete(f"/api/waitlist/{first_id}")
    assert resp.status_code == 200
    assert resp.json()["status"] == "left"
    assert resp.json()["position"] is None
    assert second.delete(f"/api/waitlist/{first_id}").status_code == 404
    resp = first.delete(f"/api/waitlist/{first_id}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "NOT_WAITLISTED"
    assert second.get("/api/me/waitlist").json()[0]["position"] == 1


def test_member_admin_and_instructor_lists(auth, make_user, make_class, grant_credits):
    c = make_class(capacity=1)
    fill_class(c, make_user, grant_credits)
    one = auth("member", full_name="Một")
    two = auth("member", full_name="Hai")
    one_id = join(one, c).json()["entryId"]
    two_id = join(two, c).json()["entryId"]

    mine = one.get("/api/me/waitlist").json()
    assert [(e["entryId"], e["position"]) for e in mine] == [(one_id, 1)]
    assert mine[0]["status"] == "waiting" and mine[0]["joinedAt"]

    admin = auth("admin")
    line = admin.get(f"/api/admin/classes/{c.id}/waitlist").json()
    assert [(e["entryId"], e["position"]) for e in line] == [(one_id, 1), (two_id, 2)]
    assert line[0]["fullName"] == "Một" and line[0]["email"] == one.user.email
    assert one.get(f"/api/admin/classes/{c.id}/waitlist").status_code == 403
    assert admin.get("/api/admin/classes/999999/waitlist").status_code == 404

    instructor = auth(user=c.instructor)
    roster = instructor.get(f"/api/instructor/classes/{c.id}/roster").json()
    assert [(e["entryId"], e["position"]) for e in roster["waitlist"]] == [
        (one_id, 1),
        (two_id, 2),
    ]


def test_cancel_promotes_first_in_line(auth, make_user, make_class, grant_credits):
    c = make_class(capacity=1)
    canceller, booking = fill_class(c, make_user, grant_credits)
    canceller_client = auth(user=canceller)
    promoted = auth("member")
    grant_credits(promoted.user, 1)
    entry_id = join(promoted, c).json()["entryId"]

    resp = canceller_client.delete(f"/api/bookings/{booking.id}")
    assert resp.status_code == 200
    entry = WaitlistEntry.objects.get(pk=entry_id)
    assert entry.status == "promoted"
    assert entry.booking.user_id == promoted.user.id
    assert credits.balance(promoted.user.id) == 0
    assert credits.balance(canceller.id) == 1
    assert Booking.objects.filter(studio_class=c, status="booked").count() == 1
    assert auth(user=c.instructor).get(f"/api/classes/{c.id}").json()["spotsLeft"] == 0
    assert subjects() == ["Đã hủy đặt lớp", "Xác nhận đặt lớp", "Bạn đã có chỗ trong lớp"]
    assert mail.outbox[1].to == [promoted.user.email]
    assert mail.outbox[2].to == [promoted.user.email]


def test_promotion_rechecks_clock_after_account_locks(
    auth, make_user, make_class, grant_credits, monkeypatch
):
    c = make_class(capacity=1)
    canceller, booking = fill_class(c, make_user, grant_credits)
    waiting = auth("member")
    grant_credits(waiting.user, 1)
    entry_id = join(waiting, c).json()["entryId"]
    real_lock_accounts = credits.lock_accounts

    def start_class_before_locking(user_ids):
        clock.set_override(c.starts_at)
        return real_lock_accounts(user_ids)

    monkeypatch.setattr("bookings.waitlist.credits.lock_accounts", start_class_before_locking)
    resp = auth(user=canceller).delete(f"/api/bookings/{booking.id}")
    assert resp.status_code == 200
    assert credits.balance(canceller.id) == 1
    entry = WaitlistEntry.objects.get(pk=entry_id)
    assert entry.status == "waiting"
    assert not Booking.objects.filter(user=waiting.user, status="booked").exists()
    assert credits.balance(waiting.user.id) == 1
    assert "Bạn đã có chỗ trong lớp" not in subjects()


def test_insufficient_members_are_skipped_and_noticed_once(
    auth, make_user, make_class, grant_credits
):
    c = make_class(capacity=1)
    owner, first_booking = fill_class(c, make_user, grant_credits)
    owner_client = auth(user=owner)
    broke = auth("member", email="broke@example.com")
    rich = auth("member", email="rich@example.com")
    grant_credits(rich.user, 1)
    broke_entry_id = join(broke, c).json()["entryId"]
    join(rich, c)

    owner_client.delete(f"/api/bookings/{first_booking.id}")
    assert credits.balance(rich.user.id) == 0
    assert WaitlistEntry.objects.get(pk=broke_entry_id).status == "waiting"
    assert broke.get("/api/me/waitlist").json()[0]["position"] == 1
    insufficient = [m for m in mail.outbox if m.subject == "Không đủ credit để nhận chỗ"]
    assert len(insufficient) == 1 and insufficient[0].to == ["broke@example.com"]

    rich_booking = Booking.objects.get(user=rich.user, status="booked")
    rich.delete(f"/api/bookings/{rich_booking.id}")
    assert len([m for m in mail.outbox if m.subject == "Không đủ credit để nhận chỗ"]) == 1
    assert c.bookings.filter(status="booked").count() == 0

    direct = make_user("member")
    grant_credits(direct, 1)
    services.book(direct, c.id)
    broke.delete(f"/api/waitlist/{broke_entry_id}")
    rejoined_id = join(broke, c).json()["entryId"]
    direct_booking = Booking.objects.get(user=direct, status="booked")
    auth(user=direct).delete(f"/api/bookings/{direct_booking.id}")
    assert WaitlistEntry.objects.get(pk=rejoined_id).status == "waiting"
    assert len([m for m in mail.outbox if m.subject == "Không đủ credit để nhận chỗ"]) == 1


def test_insufficient_notice_retried_after_failed_send(
    auth, make_user, make_class, grant_credits, monkeypatch
):
    c = make_class(capacity=1)
    owner, first_booking = fill_class(c, make_user, grant_credits)
    broke = auth("member", email="broke@example.com")
    entry_id = join(broke, c).json()["entryId"]
    from core import emails

    def fail_notice(kind, to, ctx, **kwargs):
        if kind == "waitlist_insufficient_credits":
            return False
        return emails.send_email(kind, to, ctx, **kwargs)

    monkeypatch.setattr("bookings.waitlist.send_email", fail_notice)
    auth(user=owner).delete(f"/api/bookings/{first_booking.id}")
    assert subjects().count("Không đủ credit để nhận chỗ") == 0
    assert WaitlistEntry.objects.get(pk=entry_id).credit_notice_sent_at is None

    monkeypatch.undo()
    direct = make_user("member")
    grant_credits(direct, 1)
    services.book(direct, c.id)
    direct_booking = Booking.objects.get(user=direct, status="booked")
    auth(user=direct).delete(f"/api/bookings/{direct_booking.id}")
    notices = [m for m in mail.outbox if m.subject == "Không đủ credit để nhận chỗ"]
    assert len(notices) == 1 and notices[0].to == ["broke@example.com"]
    assert WaitlistEntry.objects.get(pk=entry_id).credit_notice_sent_at is not None


def test_capacity_increase_promotes_in_order_but_not_after_start(
    auth, make_user, make_class, grant_credits
):
    admin = auth("admin")
    c = make_class(capacity=1)
    fill_class(c, make_user, grant_credits)
    members = [auth("member") for _ in range(3)]
    for m in members:
        grant_credits(m.user, 1)
        join(m, c)
    resp = admin.patch(f"/api/admin/classes/{c.id}", {"capacity": 3})
    assert resp.status_code == 200
    assert resp.json()["spotsLeft"] == 0
    statuses = [
        WaitlistEntry.objects.get(user=m.user, studio_class=c).status for m in members
    ]
    assert statuses == ["promoted", "promoted", "waiting"]

    started = make_class(capacity=1)
    fill_class(started, make_user, grant_credits)
    waiting = auth("member")
    join(waiting, started)
    started.starts_at = clock.now() - timedelta(minutes=1)
    started.save()
    resp = admin.patch(f"/api/admin/classes/{started.id}", {"capacity": 3})
    assert resp.status_code == 200
    assert WaitlistEntry.objects.get(user=waiting.user, studio_class=started).status == "waiting"


def test_open_spot_can_be_booked_directly_and_closes_entry(
    auth, make_user, make_class, grant_credits
):
    c = make_class(capacity=1)
    owner, booking = fill_class(c, make_user, grant_credits)
    owner_client = auth(user=owner)
    broke = auth("member")
    join(broke, c)
    owner_client.delete(f"/api/bookings/{booking.id}")
    assert auth(user=c.instructor).get(f"/api/classes/{c.id}").json()["spotsLeft"] == 1

    grant_credits(broke.user, 1)
    resp = broke.post(f"/api/classes/{c.id}/bookings")
    assert resp.status_code == 201
    entry = WaitlistEntry.objects.get(user=broke.user, studio_class=c)
    assert entry.status == "closed"
    assert broke.get("/api/me/waitlist").json() == []


def test_cancel_class_closes_waiting_entries_without_waitlist_email(
    auth, make_user, make_class, grant_credits
):
    c = make_class(capacity=1)
    fill_class(c, make_user, grant_credits)
    member = auth("member")
    entry_id = join(member, c).json()["entryId"]
    mail.outbox.clear()
    resp = auth("admin").post(f"/api/admin/classes/{c.id}/cancel")
    assert resp.status_code == 200
    assert WaitlistEntry.objects.get(pk=entry_id).status == "closed"
    assert subjects() == ["Lớp học đã bị hủy"]


def test_close_started_waitlists_job_retry_and_jobs_endpoint(
    auth, make_user, make_class, grant_credits, set_now, monkeypatch, client
):
    c = make_class(capacity=1)
    fill_class(c, make_user, grant_credits)
    member = auth("member")
    entry_id = join(member, c).json()["entryId"]
    mail.outbox.clear()
    set_now(c.starts_at)
    assert close_started_waitlists() == 1
    assert subjects() == ["Lớp đã bắt đầu, bạn chưa có chỗ"]
    assert WaitlistEntry.objects.get(pk=entry_id).status == "closed"
    assert close_started_waitlists() == 0

    before_start = c.starts_at - timedelta(days=1)
    set_now(before_start)
    c2 = make_class(capacity=1, starts_at=c.starts_at)
    owner2, booking2 = fill_class(c2, make_user, grant_credits)
    waiting2 = auth("member")
    grant_credits(waiting2.user, 1)
    join(waiting2, c2)
    auth(user=owner2).delete(f"/api/bookings/{booking2.id}")
    left = auth("member")
    # The first entry was promoted; this second one leaves before the job runs.
    left_entry_id = join(left, c2).json()["entryId"]
    left.delete(f"/api/waitlist/{left_entry_id}")
    mail.outbox.clear()
    set_now(c.starts_at)
    assert close_started_waitlists() == 0
    assert "Lớp đã bắt đầu, bạn chưa có chỗ" not in subjects()

    set_now(before_start)
    c3 = make_class(capacity=1, starts_at=c.starts_at)
    fill_class(c3, make_user, grant_credits)
    retry_member = auth("member")
    retry_id = join(retry_member, c3).json()["entryId"]
    mail.outbox.clear()
    set_now(c.starts_at)
    monkeypatch.setattr("bookings.jobs.send_email", lambda *a, **k: False)
    assert close_started_waitlists() == 0
    assert WaitlistEntry.objects.get(pk=retry_id).status == "waiting"
    monkeypatch.undo()
    assert close_started_waitlists() == 1

    set_now(before_start)
    c4 = make_class(capacity=1, starts_at=c.starts_at)
    fill_class(c4, make_user, grant_credits)
    join(auth("member"), c4)
    mail.outbox.clear()
    set_now(c.starts_at)
    assert client.post("/__test/jobs/run").json() == {"ran": 1}
    assert "Lớp đã bắt đầu, bạn chưa có chỗ" in subjects()


def test_close_started_waitlists_rechecks_postponed_class(
    auth, make_user, make_class, grant_credits, monkeypatch
):
    starts = clock.now() + timedelta(days=1)
    classes = [make_class(capacity=1, starts_at=starts, title=f"Lớp {i}") for i in range(2)]
    entry_ids = []
    for c in classes:
        fill_class(c, make_user, grant_credits)
        entry_ids.append(join(auth("member"), c).json()["entryId"])
    StudioClass.objects.filter(pk__in=[c.id for c in classes]).update(starts_at=clock.now())
    calls = []

    def fake_send(kind, email, ctx):
        calls.append((kind, email, ctx))
        if len(calls) == 1:
            other = next(c for c in classes if c.id != ctx["cls"].id)
            StudioClass.objects.filter(pk=other.id).update(
                starts_at=clock.now() + timedelta(days=1)
            )
        return True

    monkeypatch.setattr("bookings.jobs.send_email", fake_send)
    assert close_started_waitlists() == 1
    assert len(calls) == 1
    entries = [WaitlistEntry.objects.get(pk=entry_id) for entry_id in entry_ids]
    assert sorted(e.status for e in entries) == ["closed", "waiting"]
    postponed = next(c for c in classes if c.id != calls[0][2]["cls"].id)
    assert WaitlistEntry.objects.get(
        studio_class=postponed, status=WaitlistEntry.Status.WAITING
    )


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
def test_simultaneous_cancellations_promote_distinct_members_once(
    make_user, make_class, grant_credits
):
    c = make_class(capacity=2)
    booked = [make_user("member") for _ in range(2)]
    bookings = []
    for m in booked:
        grant_credits(m, 1)
        bookings.append(services.book(m, c.id))
    line = [make_user("member") for _ in range(3)]
    entries = []
    for m in line:
        grant_credits(m, 1)
        entries.append(waitlist.join(m, c.id))

    results = _race(
        services.cancel_booking, [(booked[0], bookings[0].id), (booked[1], bookings[1].id)]
    )
    assert results.count("ok") == 2
    active = list(Booking.objects.filter(studio_class=c, status="booked").order_by("user_id"))
    assert len(active) == 2
    assert {b.user_id for b in active} == {line[0].id, line[1].id}
    entries = [WaitlistEntry.objects.get(pk=e.id) for e in entries]
    assert [e.status for e in entries] == ["promoted", "promoted", "waiting"]
    assert len({e.booking_id for e in entries[:2]}) == 2
    for m in line[:2]:
        assert credits.balance(m.id) == 0
        assert LedgerEntry.objects.filter(user=m, reason="booking", delta=-1).count() == 1


@pytest.mark.django_db(transaction=True)
def test_cross_class_cancellations_do_not_deadlock(make_user, make_class, grant_credits):
    for _ in range(5):
        x = make_class(capacity=1, title="X")
        y = make_class(capacity=1, title="Y")
        a = make_user("member", email=f"a{_}@example.com")
        b = make_user("member", email=f"b{_}@example.com")
        grant_credits(a, 2)
        grant_credits(b, 2)
        a_x = services.book(a, x.id)
        b_y = services.book(b, y.id)
        waitlist.join(b, x.id)
        waitlist.join(a, y.id)
        results = _race(services.cancel_booking, [(a, a_x.id), (b, b_y.id)])
        assert results.count("ok") == 2
        assert Booking.objects.filter(user=a, studio_class=y, status="booked").exists()
        assert Booking.objects.filter(user=b, studio_class=x, status="booked").exists()
        assert credits.balance(a.id) == credits.balance(b.id) == 1
