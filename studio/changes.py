from datetime import timedelta

from accounts.models import User
from bookings.models import RESERVED_BOOKING_STATUSES, Booking, ScheduleChangeGrace, WaitlistEntry
from core import clock
from core.emails import send_email
from studio.models import StudioClass

FREE_CANCEL_WINDOW = timedelta(hours=48)
START_CHANGE_THRESHOLD = timedelta(minutes=60)


def record_change(before: StudioClass, after: StudioClass, now) -> list:
    instructor_changed = before.instructor_id != after.instructor_id
    time_changed = (before.starts_at, before.ends_at) != (after.starts_at, after.ends_at)
    if not (instructor_changed or time_changed):
        return []

    grace_recipient_ids = set(
        after.waitlist_entries.filter(status=WaitlistEntry.Status.WAITING).values_list(
            "user_id", flat=True
        )
    )
    recipient_ids = grace_recipient_ids.copy()
    for user_id, status in after.bookings.filter(status__in=RESERVED_BOOKING_STATUSES).values_list(
        "user_id", "status"
    ):
        recipient_ids.add(user_id)
        if status == Booking.Status.BOOKED:
            grace_recipient_ids.add(user_id)
    if not recipient_ids:
        return []

    free_cancel_until = None
    if grace_recipient_ids and abs(after.starts_at - before.starts_at) > START_CHANGE_THRESHOLD:
        free_cancel_until = now + FREE_CANCEL_WINDOW
        ScheduleChangeGrace.objects.bulk_create(
            [
                ScheduleChangeGrace(
                    user_id=user_id, studio_class=after, free_cancel_until=free_cancel_until
                )
                for user_id in grace_recipient_ids
            ],
            update_conflicts=True,
            update_fields=["free_cancel_until"],
            unique_fields=["studio_class", "user"],
        )

    ctx = {"cls": after}
    if instructor_changed:
        ctx.update(
            instructor_changed=True,
            old_instructor=before.instructor.full_name,
            new_instructor=after.instructor.full_name,
        )
    if time_changed:
        ctx.update(
            time_changed=True,
            old_start=clock.format_vi(before.starts_at),
            new_start=clock.format_vi(after.starts_at),
            old_end=clock.format_vi(before.ends_at),
            new_end=clock.format_vi(after.ends_at),
        )

    deadline = clock.format_vi(free_cancel_until) if free_cancel_until else None
    return [
        (
            user,
            {
                **ctx,
                "user": user,
                "free_cancel_until": deadline if user.pk in grace_recipient_ids else None,
            },
        )
        for user in User.objects.filter(pk__in=recipient_ids)
    ]


def send_change_emails(emails) -> None:
    for user, ctx in emails:
        send_email("class_changed", user.email, ctx)
