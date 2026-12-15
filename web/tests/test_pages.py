import re
from datetime import timedelta

import pytest

from billing import credits
from billing.models import Checkout, CreditPack
from bookings.models import Booking
from core import clock
from studio.models import StudioClass

pytestmark = pytest.mark.django_db


def html(resp) -> str:
    return resp.content.decode()


def has(resp, testid) -> bool:
    return f'data-testid="{testid}"' in html(resp)


@pytest.fixture
def member_client(client, make_user):
    user = make_user(email="m@example.com")
    client.force_login(user)
    client.user = user
    return client


def test_classes_page_lists_week_and_navigates(client, make_class, set_now):
    now = clock.now()
    set_now(now)
    make_class(title="Yoga sáng", starts_at=now + timedelta(hours=2))
    make_class(title="Tuần sau", starts_at=now + timedelta(days=8))
    resp = client.get("/classes")
    assert html(resp).count('data-testid="class-row"') == 1
    for testid in [
        "class-title",
        "class-time",
        "class-spots",
        "btn-book",
        "btn-prev-week",
        "btn-next-week",
    ]:
        assert has(resp, testid)
    assert clock.format_vi(now + timedelta(hours=2)) in html(resp)
    nxt = re.search(r'data-testid="btn-next-week" href="([^"]+)"', html(resp)).group(1)
    assert "Tuần sau" in html(client.get(nxt))


def test_book_from_classes_page(member_client, make_class, grant_credits):
    c = make_class(credit_cost=2)
    grant_credits(member_client.user, 3)
    resp = member_client.post(f"/classes/{c.id}/book", {"next": "/classes"}, follow=True)
    assert has(resp, "toast-success")
    assert credits.balance(member_client.user.id) == 1
    resp = member_client.post(f"/classes/{c.id}/book", follow=True)
    assert has(resp, "toast-error")


def test_anonymous_booking_redirects_to_login(client, make_class):
    c = make_class()
    resp = client.post(f"/classes/{c.id}/book", {"next": "/classes?start=2026-03-09"})
    assert resp.status_code == 302
    assert resp["Location"] == "/login?next=%2Fclasses%3Fstart%3D2026-03-09"
    assert client.post(f"/classes/{c.id}/book")["Location"] == "/login"


def test_me_page_buy_and_cancel(member_client, make_class, grant_credits):
    pack = CreditPack.objects.create(name="Gói 5", credits=5, price_vnd=500000)
    CreditPack.objects.create(name="Cũ", credits=1, price_vnd=1, is_active=False)
    c = make_class()
    grant_credits(member_client.user, 2)
    member_client.post(f"/classes/{c.id}/book")
    resp = member_client.get("/me")
    for testid in ["credit-balance", "pack-row", "btn-buy", "booking-row", "btn-cancel-booking"]:
        assert has(resp, testid)
    assert html(resp).count('data-testid="pack-row"') == 1
    resp = member_client.post(f"/me/packs/{pack.id}/buy")
    checkout = Checkout.objects.get()
    assert resp["Location"] == f"/fakepay/{checkout.id}"
    booking = Booking.objects.get()
    resp = member_client.post(f"/me/bookings/{booking.id}/cancel", follow=True)
    assert has(resp, "toast-success")
    assert credits.balance(member_client.user.id) == 2
    assert not has(resp, "btn-cancel-booking")


def test_cancel_confirmation_shows_refund_preview(member_client, make_class, grant_credits):
    c = make_class(starts_at=clock.now() + timedelta(hours=12), credit_cost=3)
    grant_credits(member_client.user, 3)
    member_client.post(f"/classes/{c.id}/book")
    booking = Booking.objects.get()

    resp = member_client.get(f"/me/bookings/{booking.id}/cancel/confirm")
    assert resp.status_code == 200
    assert has(resp, "cancel-refund-preview")
    assert "1/3 buổi" in html(resp)


def test_cancel_confirmation_requires_reconfirmation_when_refund_falls(
    member_client, make_class, grant_credits, set_now
):
    initial = clock.now()
    set_now(initial)
    c = make_class(starts_at=initial + timedelta(hours=2, seconds=1), credit_cost=2)
    grant_credits(member_client.user, 2)
    member_client.post(f"/classes/{c.id}/book")
    booking = Booking.objects.get()

    resp = member_client.get(f"/me/bookings/{booking.id}/cancel/confirm")
    assert "1/2 buổi" in html(resp)
    set_now(initial + timedelta(seconds=2))
    resp = member_client.post(
        f"/me/bookings/{booking.id}/cancel", {"expectedRefund": "1"}
    )
    assert resp.status_code == 200
    assert has(resp, "cancel-refund-preview")
    assert "0/2 buổi" in html(resp)
    booking.refresh_from_db()
    assert booking.status == "booked"
    assert credits.balance(member_client.user.id) == 0

    resp = member_client.post(
        f"/me/bookings/{booking.id}/cancel", {"expectedRefund": "0"}, follow=True
    )
    assert has(resp, "toast-success")
    booking.refresh_from_db()
    assert booking.status == "late_cancelled"
    assert booking.refunded_credits == 0


def test_fakepay_success_lands_on_me(member_client, monkeypatch):
    pack = CreditPack.objects.create(name="Gói 5", credits=5, price_vnd=500000)
    member_client.post(f"/me/packs/{pack.id}/buy")
    checkout = Checkout.objects.get()

    def deliver(body, signature):
        from billing.services import handle_webhook

        handle_webhook(body, signature)
        return 200

    monkeypatch.setattr("billing.fakepay.post_webhook", deliver)
    resp = member_client.post(f"/fakepay/{checkout.id}", {"result": "success"}, follow=True)
    assert resp.redirect_chain[-1][0] == "/me"
    assert has(resp, "toast-success")
    assert re.search(r'data-testid="credit-balance">5<', html(resp))


def test_role_pages_are_protected(client, make_user):
    assert client.get("/me")["Location"] == "/login?next=%2Fme"
    client.force_login(make_user(email="m@example.com"))
    assert client.get("/admin")["Location"] == "/classes"
    assert client.get("/")["Location"] == "/classes"


def test_admin_creates_class_pack_and_instructor(client, make_user):
    admin = make_user("admin", email="boss@example.com")
    inst = make_user("instructor", email="i@example.com", full_name="Lan")
    client.force_login(admin)
    resp = client.get("/admin")
    for testid in [
        "input-title",
        "input-description",
        "input-starts-at",
        "input-duration",
        "input-capacity",
        "input-credit-cost",
        "select-instructor",
        "btn-save",
    ]:
        assert has(resp, testid)
    form = {
        "action": "create_class",
        "title": "Pilates",
        "description": "",
        "startsAt": "2030-03-14T07:00",
        "durationMinutes": "60",
        "capacity": "8",
        "creditCost": "2",
        "instructorId": str(inst.id),
    }
    resp = client.post("/admin", form, follow=True)
    assert (
        has(resp, "toast-success")
        and has(resp, "admin-class-row")
        and has(resp, "btn-cancel-class")
    )
    c = StudioClass.objects.get()
    assert clock.format_vi(c.starts_at) == "Thứ Năm, 14/03/2030 lúc 07:00"
    resp = client.post("/admin", {**form, "capacity": "0"})
    assert resp.status_code == 400 and has(resp, "toast-error") and "Sức chứa" in html(resp)
    pack = {"action": "create_pack", "name": "Gói 10", "credits": "10", "priceVnd": "900000"}
    assert has(client.post("/admin", pack, follow=True), "admin-pack-row")
    invite = {"action": "invite_instructor", "email": "new@example.com", "fullName": "Hoa"}
    assert has(client.post("/admin", invite, follow=True), "toast-success")
    resp = client.post(f"/admin/classes/{c.id}/cancel", follow=True)
    assert has(resp, "toast-success")
    c.refresh_from_db()
    assert c.status == "cancelled"


def test_instructor_page_shows_roster(client, make_user, make_class, grant_credits):
    inst = make_user("instructor", email="i@example.com")
    c = make_class(instructor=inst)
    member = make_user(email="m@example.com", full_name="Mai")
    grant_credits(member, 1)
    from bookings import services

    services.book(member, c.id)
    client.force_login(inst)
    resp = client.get("/instructor")
    assert html(resp).count('data-testid="roster-row"') == 1 and "Mai" in html(resp)


@pytest.mark.parametrize("start", ["garbage", "9999-12-30", "0001-01-01"])
def test_classes_page_bad_start_falls_back_to_this_week(client, start):
    resp = client.get(f"/classes?start={start}")
    assert resp.status_code == 200
    assert resp.context["start"] == clock.today()


def test_waitlist_web_flow(member_client, make_user, make_class, grant_credits):
    from bookings import services

    c = make_class(capacity=1)
    owner = make_user("member")
    grant_credits(owner, 1)
    services.book(owner, c.id)
    make_class(title="Còn chỗ")

    resp = member_client.get("/classes")
    assert html(resp).count('data-testid="btn-join-waitlist"') == 1

    resp = member_client.post(f"/classes/{c.id}/waitlist", {"next": "/classes"}, follow=True)
    assert has(resp, "toast-success")
    assert "Đang chờ #1" in html(resp)

    resp = member_client.get("/me")
    assert has(resp, "waitlist-row")
    assert re.search(r'data-testid="waitlist-position">1<', html(resp))
    assert has(resp, "btn-leave-waitlist")
    entry_id = re.search(r'data-entry-id="(\d+)"', html(resp)).group(1)

    resp = member_client.post(f"/me/waitlist/{entry_id}/leave", follow=True)
    assert has(resp, "toast-success")
    assert not has(resp, "waitlist-row")
    assert "Bạn không ở trong danh sách chờ nào." in html(resp)

    member_client.post(f"/classes/{c.id}/waitlist")
    member_client.force_login(c.instructor)
    resp = member_client.get("/instructor")
    assert has(resp, "roster-waitlist-row")


def test_waitlist_offer_can_be_accepted_from_me_page(
    client, member_client, make_user, make_class, grant_credits, set_now
):
    from bookings import services

    now = clock.now()
    set_now(now)
    c = make_class(starts_at=now + timedelta(minutes=90), capacity=1)
    owner = make_user("member", email="owner@example.com")
    grant_credits(owner, 1)
    owner_booking = services.book(owner, c.id)
    grant_credits(member_client.user, 1)
    member_client.post(f"/classes/{c.id}/waitlist")
    services.cancel_booking(owner, owner_booking.id)

    resp = member_client.get("/me")
    assert has(resp, "btn-accept-offer")
    entry_id = re.search(r'data-entry-id="(\d+)"', html(resp)).group(1)
    resp = member_client.post(f"/me/waitlist/{entry_id}/accept", follow=True)
    assert has(resp, "toast-success")
    assert credits.balance(member_client.user.id) == 0
    assert Booking.objects.filter(user=member_client.user, studio_class=c, status="booked").exists()


def test_instructor_marks_attendance_from_roster(
    client, make_user, make_class, grant_credits, set_now
):
    now = clock.now()
    set_now(now)
    inst = make_user("instructor", email="attendance@example.com")
    c = make_class(instructor=inst, starts_at=now + timedelta(minutes=10))
    member = make_user(email="student@example.com", full_name="Mai")
    grant_credits(member, 1)
    from bookings import services

    booking = services.book(member, c.id)
    client.force_login(inst)
    resp = client.get("/instructor")
    assert has(resp, "btn-mark-attended") and has(resp, "btn-mark-noshow")

    resp = client.post(
        f"/instructor/classes/{c.id}/attendance",
        {"bookingId": str(booking.id), "status": "no_show"},
        follow=True,
    )
    assert has(resp, "toast-success")
    booking.refresh_from_db()
    assert booking.status == "no_show"
    assert "Vắng mặt" in html(resp)
