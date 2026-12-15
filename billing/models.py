import uuid

from django.conf import settings
from django.db import models


class CreditPack(models.Model):
    name = models.CharField(max_length=200)
    credits = models.PositiveIntegerField()
    price_vnd = models.PositiveBigIntegerField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["price_vnd", "id"]

    def __str__(self):
        return self.name


class Checkout(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Chờ thanh toán"
        PAID = "paid", "Đã thanh toán"
        FAILED = "failed", "Thất bại"
        EXPIRED = "expired", "Hết hạn"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="checkouts"
    )
    pack = models.ForeignKey(CreditPack, on_delete=models.PROTECT, related_name="checkouts")
    credits = models.PositiveIntegerField()
    amount_vnd = models.PositiveBigIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField(db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Checkout({self.id}, {self.status})"


class PaymentEvent(models.Model):
    """Every authentic webhook delivery, keyed by eventId for idempotency."""

    event_id = models.CharField(max_length=200, unique=True)
    type = models.CharField(max_length=50)
    checkout_id = models.CharField(max_length=64)
    amount_vnd = models.BigIntegerField(null=True)
    outcome = models.CharField(max_length=50)
    payload = models.JSONField()
    received_at = models.DateTimeField()

    def __str__(self):
        return f"PaymentEvent({self.event_id}, {self.outcome})"


class CreditAccount(models.Model):
    """Cached balance per user; the row is locked for every balance change."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="credit_account"
    )
    balance = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(balance__gte=0), name="balance_non_negative")
        ]

    def __str__(self):
        return f"CreditAccount({self.user_id}: {self.balance})"


class LedgerEntry(models.Model):
    class Reason(models.TextChoices):
        PURCHASE = "purchase"
        BOOKING = "booking"
        BOOKING_REFUND = "booking_refund"
        CLASS_CANCELLED_REFUND = "class_cancelled_refund"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ledger_entries"
    )
    delta = models.IntegerField()
    reason = models.CharField(max_length=40, choices=Reason.choices)
    ref = models.CharField(max_length=100)
    at = models.DateTimeField()

    class Meta:
        ordering = ["-at", "-id"]

    def __str__(self):
        return f"{self.user_id} {self.delta:+d} {self.reason}"
