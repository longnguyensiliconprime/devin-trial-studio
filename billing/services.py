import hashlib
import hmac
import json
import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction

from billing import credits
from billing.models import Checkout, CreditPack, LedgerEntry, PaymentEvent
from core import clock
from core.emails import send_email
from core.errors import ApiError

logger = logging.getLogger(__name__)

CHECKOUT_TTL = timedelta(minutes=30)
EVENT_TYPES = {"checkout.succeeded", "checkout.failed"}


def sign(raw_body: bytes) -> str:
    return hmac.new(settings.FAKEPAY_SECRET.encode(), raw_body, hashlib.sha256).hexdigest()


def signature_valid(raw_body: bytes, signature: str | None) -> bool:
    return bool(signature) and hmac.compare_digest(sign(raw_body), signature.strip())


def start_checkout(user, pack_id: int) -> Checkout:
    pack = CreditPack.objects.filter(pk=pack_id, is_active=True).first()
    if pack is None:
        raise ApiError(404, "NOT_FOUND", "Không tìm thấy gói.")
    now = clock.now()
    return Checkout.objects.create(
        user=user,
        pack=pack,
        credits=pack.credits,
        amount_vnd=pack.price_vnd,
        created_at=now,
        expires_at=now + CHECKOUT_TTL,
    )


def _validate_event(payload) -> dict:
    if not isinstance(payload, dict):
        raise ApiError(422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ.", {"body": "object"})
    fields = {}
    if not isinstance(payload.get("eventId"), str) or not payload["eventId"]:
        fields["eventId"] = "required string"
    if payload.get("type") not in EVENT_TYPES:
        fields["type"] = "checkout.succeeded | checkout.failed"
    if not isinstance(payload.get("checkoutId"), str) or not payload["checkoutId"]:
        fields["checkoutId"] = "required string"
    amount = payload.get("amountVnd")
    if not isinstance(amount, int) or isinstance(amount, bool):
        fields["amountVnd"] = "integer"
    if fields:
        raise ApiError(422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ.", fields)
    return payload


def _lock_checkout(checkout_id: str) -> Checkout | None:
    try:
        uuid.UUID(checkout_id)
    except ValueError:
        return None
    return (
        Checkout.objects.select_for_update(of=("self",))
        .select_related("user", "pack")
        .filter(pk=checkout_id)
        .first()
    )


def handle_webhook(raw_body: bytes, signature: str | None) -> str:
    """Apply a FakePay webhook; return the outcome. The only path that grants purchased credits."""
    if not signature_valid(raw_body, signature):
        raise ApiError(401, "INVALID_SIGNATURE", "Chữ ký không hợp lệ.")
    try:
        payload = json.loads(raw_body)
    except ValueError as exc:
        raise ApiError(400, "INVALID_JSON", "Dữ liệu JSON không hợp lệ.") from exc
    event = _validate_event(payload)
    now = clock.now()
    granted = None
    with transaction.atomic():
        try:
            with transaction.atomic():
                record = PaymentEvent.objects.create(
                    event_id=event["eventId"],
                    type=event["type"],
                    checkout_id=event["checkoutId"][:64],
                    amount_vnd=event["amountVnd"],
                    outcome="processing",
                    payload=payload,
                    received_at=now,
                )
        except IntegrityError:
            return "duplicate"
        checkout = _lock_checkout(event["checkoutId"])
        if checkout is None:
            outcome = "unknown_checkout"
        elif checkout.status != Checkout.Status.PENDING:
            outcome = f"ignored_{checkout.status}"
        elif checkout.expires_at <= now:
            checkout.status = Checkout.Status.EXPIRED
            checkout.completed_at = now
            checkout.save(update_fields=["status", "completed_at"])
            outcome = "expired"
        elif event["type"] == "checkout.failed":
            checkout.status = Checkout.Status.FAILED
            checkout.completed_at = now
            checkout.save(update_fields=["status", "completed_at"])
            outcome = "failed"
        elif event["amountVnd"] != checkout.amount_vnd:
            outcome = "amount_mismatch"
        else:
            credits.apply(
                checkout.user_id,
                checkout.credits,
                LedgerEntry.Reason.PURCHASE,
                f"checkout:{checkout.id}",
                now,
            )
            checkout.status = Checkout.Status.PAID
            checkout.completed_at = now
            checkout.save(update_fields=["status", "completed_at"])
            outcome = "granted"
            granted = checkout
        record.outcome = outcome
        record.save(update_fields=["outcome"])
    if outcome in {"amount_mismatch", "unknown_checkout"} or outcome.startswith("ignored_"):
        logger.warning(
            "FakePay event %s for checkout %s not applied: %s (amount %s)",
            event["eventId"],
            event["checkoutId"],
            outcome,
            event["amountVnd"],
        )
    if granted is not None:
        send_email(
            "receipt",
            granted.user.email,
            {"checkout": granted, "user": granted.user, "paid_at": clock.format_vi(now)},
        )
    return outcome


def expire_checkouts() -> int:
    """Background job: mark unpaid checkouts older than 30 minutes as expired."""
    now = clock.now()
    return Checkout.objects.filter(status=Checkout.Status.PENDING, expires_at__lte=now).update(
        status=Checkout.Status.EXPIRED, completed_at=now
    )
