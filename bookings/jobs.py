from datetime import timedelta

from bookings.models import Booking, WaitlistEntry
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
    due = (
        WaitlistEntry.objects.filter(
            status=WaitlistEntry.Status.WAITING, studio_class__starts_at__lte=now
        )
        .select_related("user", "studio_class", "studio_class__instructor")
        .order_by("id")
    )
    sent = 0
    for entry in due:
        claimed = WaitlistEntry.objects.filter(
            pk=entry.pk, status=WaitlistEntry.Status.WAITING
        ).update(status=WaitlistEntry.Status.CLOSED, ended_at=now)
        if not claimed:
            continue
        c = entry.studio_class
        ctx = {"user": entry.user, "cls": c, "when": clock.format_vi(c.starts_at)}
        if send_email("waitlist_closed", entry.user.email, ctx):
            sent += 1
        else:
            WaitlistEntry.objects.filter(pk=entry.pk).update(
                status=WaitlistEntry.Status.WAITING, ended_at=None
            )
    return sent
