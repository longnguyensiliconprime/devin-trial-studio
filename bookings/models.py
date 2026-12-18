from django.conf import settings
from django.db import models

from studio.models import StudioClass


class Booking(models.Model):
    class Status(models.TextChoices):
        BOOKED = "booked"
        CANCELLED = "cancelled"
        LATE_CANCELLED = "late_cancelled"
        ATTENDED = "attended"
        NO_SHOW = "no_show"

    class CancelReason(models.TextChoices):
        MEMBER = "member"
        CLASS_CANCELLED = "class_cancelled"

    class RefundReason(models.TextChoices):
        SCHEDULE_CHANGED = "SCHEDULE_CHANGED"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bookings"
    )
    studio_class = models.ForeignKey(StudioClass, on_delete=models.CASCADE, related_name="bookings")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.BOOKED)
    credits_paid = models.PositiveIntegerField()
    created_at = models.DateTimeField()
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=20, choices=CancelReason.choices, blank=True)
    refunded_credits = models.PositiveIntegerField(default=0)
    refund_reason = models.CharField(max_length=20, choices=RefundReason.choices, blank=True)
    reminder_sent_at = models.DateTimeField(null=True, blank=True)
    attendance_marked_at = models.DateTimeField(null=True, blank=True)
    attendance_marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="attendance_marks",
    )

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


RESERVED_BOOKING_STATUSES = (
    Booking.Status.BOOKED,
    Booking.Status.ATTENDED,
    Booking.Status.NO_SHOW,
)


class ScheduleChangeGrace(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    studio_class = models.ForeignKey(StudioClass, on_delete=models.CASCADE)
    free_cancel_until = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["studio_class", "user"], name="one_schedule_change_grace_per_member_class"
            )
        ]

    def __str__(self):
        return f"ScheduleChangeGrace({self.user_id} -> {self.studio_class_id})"


class MemberSuspension(models.Model):
    """The member's current booking suspension, keyed by user so starts are serialized."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="booking_suspension"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(db_index=True)
    email_sent_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"MemberSuspension({self.user_id} until {self.ends_at})"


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
    offered_at = models.DateTimeField(null=True, blank=True)
    offer_expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    offer_expired_at = models.DateTimeField(null=True, blank=True)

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
