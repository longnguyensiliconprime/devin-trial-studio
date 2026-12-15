from datetime import timedelta

from django.db import transaction

from bookings import services, waitlist
from bookings.models import Booking, MemberSuspension, WaitlistEntry
from core import clock
from core.emails import send_email
from studio.models import StudioClass

REMINDER_LEAD = timedelta(hours=24)
REMINDER_WINDOW = timedelta(minutes=5)


def send_reminders() -> int:
    """Email each booked member once, when their class starts in 24h (+/- 5 minutes)."""
    now = clock.now()
    due = (
        Booking.objects.filter(
            status=Booking.Status.BOOKED,
            reminder_sent_at__isnull=True,
            studio_class__status=StudioClass.Status.SCHEDULED,
            studio_class__starts_at__gte=now + REMINDER_LEAD - REMINDER_WINDOW,
            studio_class__starts_at__lte=now + REMINDER_LEAD + REMINDER_WINDOW,
        )
        .select_related("user", "studio_class", "studio_class__instructor")
        .order_by("id")
    )
    sent = 0
    for booking in due:
        # Claim the booking first so a concurrent worker / jobs-run call cannot send it again.
        claimed = Booking.objects.filter(
            pk=booking.pk, status=Booking.Status.BOOKED, reminder_sent_at__isnull=True
        ).update(reminder_sent_at=now)
        if not claimed:
            continue
        c = booking.studio_class
        ctx = {"user": booking.user, "cls": c, "when": clock.format_vi(c.starts_at)}
        if send_email("reminder", booking.user.email, ctx):
            sent += 1
        else:
            Booking.objects.filter(pk=booking.pk).update(reminder_sent_at=None)
    return sent


def close_started_waitlists() -> int:
    """Close waiting entries once their class has started, retrying after mail failures."""
    now = clock.now()
    candidates = list(
        WaitlistEntry.objects.filter(
            status=WaitlistEntry.Status.WAITING, studio_class__starts_at__lte=now
        )
        .order_by("id")
        .values_list("id", flat=True)
    )
    sent = 0
    for entry_id in candidates:
        with transaction.atomic():
            class_id = (
                WaitlistEntry.objects.filter(pk=entry_id)
                .values_list("studio_class_id", flat=True)
                .first()
            )
            if class_id is None:
                continue
            c = (
                StudioClass.objects.select_for_update(of=("self",))
                .select_related("instructor")
                .filter(pk=class_id)
                .first()
            )
            entry = (
                WaitlistEntry.objects.select_for_update(of=("self",))
                .select_related("user")
                .filter(pk=entry_id)
                .first()
            )
            if (
                c is None
                or entry is None
                or entry.status != WaitlistEntry.Status.WAITING
                or c.status != StudioClass.Status.SCHEDULED
                or c.starts_at > now
            ):
                continue
            entry.status = WaitlistEntry.Status.CLOSED
            entry.ended_at = now
            entry.save(update_fields=["status", "ended_at"])
        ctx = {"user": entry.user, "cls": c, "when": clock.format_vi(c.starts_at)}
        if send_email("waitlist_closed", entry.user.email, ctx):
            sent += 1
        else:
            WaitlistEntry.objects.filter(
                pk=entry_id, status=WaitlistEntry.Status.CLOSED
            ).update(status=WaitlistEntry.Status.WAITING, ended_at=None)
    return sent


def mark_unmarked_attended() -> int:
    now = clock.now()
    candidates = list(
        Booking.objects.filter(
            status=Booking.Status.BOOKED,
            studio_class__starts_at__lte=now - services.ATTENDANCE_AFTER_END,
        )
        .select_related("studio_class")
        .order_by("id")
    )
    marked = 0
    for booking in candidates:
        if booking.studio_class.ends_at + services.ATTENDANCE_AFTER_END > now:
            continue
        marked += Booking.objects.filter(pk=booking.pk, status=Booking.Status.BOOKED).update(
            status=Booking.Status.ATTENDED, attendance_marked_at=now
        )
    return marked


def send_suspension_emails() -> int:
    sent = 0
    pending = MemberSuspension.objects.filter(email_sent_at__isnull=True).order_by("id")
    for suspension in pending:
        if services.deliver_suspension_email(suspension):
            sent += 1
    return sent


def expire_waitlist_offers() -> int:
    now = clock.now()
    candidates = list(
        WaitlistEntry.objects.filter(
            status=WaitlistEntry.Status.WAITING, offer_expires_at__lte=now
        )
        .order_by("offer_expires_at", "id")
        .values_list("id", flat=True)
    )
    expired = 0
    for entry_id in candidates:
        emails = waitlist.expire_offer(entry_id, now)
        if emails is None:
            continue
        expired += 1
        waitlist.send_all(emails)
    return expired
