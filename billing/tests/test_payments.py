import json
from datetime import timedelta

import pytest
from django.core import mail

from billing import fakepay, services
from billing.models import Checkout, PaymentEvent
from core import clock

pytestmark = pytest.mark.django_db


@pytest.fixture
def pack(auth):
    resp = auth("admin").post(
        "/api/admin/packs", {"name": "Gói 10 buổi", "credits": 10, "priceVnd": 1500000}
    )
    assert resp.status_code == 201
    return resp.json()


@pytest.fixture
def member(auth):
    return auth("member")


def start(member, pack):
    resp = member.post(f"/api/packs/{pack['id']}/checkout")
    assert resp.status_code == 201
    return resp.json()


def deliver(client, payload, secret=None, signature=None):
    body = json.dumps(payload).encode()
    if signature is None:
        signature = services.sign(body) if secret is None else "0" * 64
    return client.generic(
        "POST",
        "/api/payments/webhook",
        body,
        content_type="application/json",
        HTTP_X_FAKEPAY_SIGNATURE=signature,
    )


def event(checkout_id, type_="checkout.succeeded", amount=1500000, event_id="evt_1"):
    return {"eventId": event_id, "type": type_, "checkoutId": checkout_id, "amountVnd": amount}


def balance(member):
    return member.get("/api/me/credits").json()["balance"]


def test_packs_admin_and_public(auth, pack, api):
    admin = auth("admin")
    assert [p["name"] for p in api.get("/api/packs").json()] == ["Gói 10 buổi"]
    resp = admin.patch(f"/api/admin/packs/{pack['id']}", {"isActive": False})
    assert resp.json()["isActive"] is False
    assert api.get("/api/packs").json() == []
    assert len(admin.get("/api/admin/packs").json()) == 1
    assert auth("member").post("/api/admin/packs", {}).status_code == 403
    resp = admin.post("/api/admin/packs", {"name": "x", "credits": 0, "priceVnd": 1})
    assert resp.status_code == 422


def test_checkout_returns_fakepay_url(member, pack):
    co = start(member, pack)
    assert co["payUrl"] == f"/fakepay/{co['checkoutId']}"


def test_inactive_pack_cannot_be_bought(auth, member, pack):
    auth("admin").patch(f"/api/admin/packs/{pack['id']}", {"isActive": False})
    assert member.post(f"/api/packs/{pack['id']}/checkout").status_code == 404


def test_success_webhook_grants_once(client, member, pack):
    co = start(member, pack)
    resp = deliver(client, event(co["checkoutId"]))
    assert resp.status_code == 200
    assert balance(member) == 10
    assert [m.subject for m in mail.outbox] == ["Biên nhận thanh toán"]
    assert deliver(client, event(co["checkoutId"])).status_code == 200
    assert deliver(client, event(co["checkoutId"], event_id="evt_2")).status_code == 200
    body = member.get("/api/me/credits").json()
    assert body["balance"] == 10
    assert [(e["delta"], e["reason"]) for e in body["ledger"]] == [(10, "purchase")]
    assert body["ledger"][0]["ref"] == f"checkout:{co['checkoutId']}"
    assert len(mail.outbox) == 1


def test_bad_signature_changes_nothing(client, member, pack):
    co = start(member, pack)
    resp = deliver(client, event(co["checkoutId"]), secret="wrong")
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_SIGNATURE"
    resp = client.post("/api/payments/webhook", event(co["checkoutId"]), "application/json")
    assert resp.status_code == 401
    assert balance(member) == 0
    assert PaymentEvent.objects.count() == 0


def test_amount_mismatch_grants_nothing(client, member, pack):
    co = start(member, pack)
    assert deliver(client, event(co["checkoutId"], amount=1000)).status_code == 200
    assert balance(member) == 0
    assert PaymentEvent.objects.get().outcome == "amount_mismatch"
    deliver(client, event(co["checkoutId"], type_="checkout.failed", amount=1, event_id="evt_2"))
    assert Checkout.objects.get().status == "pending"
    deliver(client, event(co["checkoutId"], event_id="evt_3"))
    assert balance(member) == pack["credits"]


def test_failed_webhook(client, member, pack):
    co = start(member, pack)
    deliver(client, event(co["checkoutId"], type_="checkout.failed"))
    assert Checkout.objects.get().status == "failed"
    deliver(client, event(co["checkoutId"], event_id="evt_2"))
    assert balance(member) == 0


def test_expired_checkout_grants_nothing(client, member, pack, set_now):
    now = clock.now()
    set_now(now)
    co = start(member, pack)
    set_now(now + timedelta(minutes=31))
    assert services.expire_checkouts() == 1
    assert Checkout.objects.get().status == "expired"
    deliver(client, event(co["checkoutId"]))
    assert balance(member) == 0


def test_late_success_without_job_run_grants_nothing(client, member, pack, set_now):
    now = clock.now()
    set_now(now)
    co = start(member, pack)
    set_now(now + timedelta(minutes=30))
    deliver(client, event(co["checkoutId"]))
    assert balance(member) == 0
    assert Checkout.objects.get().status == "expired"


def test_webhook_validation(client):
    resp = deliver(client, {"eventId": "e", "type": "nope"})
    assert resp.status_code == 422
    assert set(resp.json()["error"]["fields"]) == {"type", "checkoutId", "amountVnd"}


def test_fakepay_page_sends_signed_webhook(client, member, pack, monkeypatch):
    co = start(member, pack)

    def post_via_test_client(body, signature):
        return client.generic(
            "POST",
            "/api/payments/webhook",
            body,
            content_type="application/json",
            HTTP_X_FAKEPAY_SIGNATURE=signature,
        ).status_code

    monkeypatch.setattr(fakepay, "post_webhook", post_via_test_client)
    page = client.get(co["payUrl"]).content.decode()
    assert 'data-testid="fakepay-success"' in page and 'data-testid="fakepay-fail"' in page
    assert "Trạng thái: Chờ thanh toán" in page
    resp = client.post(co["payUrl"], {"result": "success"}, follow=True)
    assert 'data-testid="toast-success"' in resp.content.decode()
    assert balance(member) == 10
    resp = client.post(co["payUrl"], {"result": "fail"}, follow=True)
    page = resp.content.decode()
    assert 'data-testid="toast-error"' in page and 'data-testid="toast-success"' not in page
    assert balance(member) == 10
