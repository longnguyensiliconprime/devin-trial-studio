from django.conf import settings
from django.db import models

from studio.models import StudioClass


class Booking(models.Model):
    class Status(models.TextChoices):
        BOOKED = "booked"
        CANCELLED = "cancelled"

    class CancelReason(models.TextChoices):
        MEMBER = "member"
        CLASS_CANCELLED = "class_cancelled"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bookings"
    )
    studio_class = models.ForeignKey(StudioClass, on_delete=models.CASCADE, related_name="bookings")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.BOOKED)
    credits_paid = models.PositiveIntegerField()
    created_at = models.DateTimeField()
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=20, choices=CancelReason.choices, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "studio_class"],
                condition=models.Q(status="booked"),
                name="one_active_booking_per_member_class",
            )
        ]

    def __str__(self):
        return f"Booking({self.user_id} -> {self.studio_class_id}, {self.status})"


class WaitlistEntry(models.Model):
    class Status(models.TextChoices):
        WAITING = "waiting"
        PROMOTED = "promoted"
        LEFT = "left"
        CLOSED = "closed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="waitlist_entries"
    )
    studio_class = models.ForeignKey(
        StudioClass, on_delete=models.CASCADE, related_name="waitlist_entries"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING)
    created_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    booking = models.ForeignKey(
        Booking, on_delete=models.SET_NULL, null=True, blank=True, related_name="waitlist_entries"
    )
    credit_notice_sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "studio_class"],
                condition=models.Q(status="waiting"),
                name="one_waiting_entry_per_member_class",
            )
        ]

    def __str__(self):
        return f"WaitlistEntry({self.user_id} -> {self.studio_class_id}, {self.status})"
