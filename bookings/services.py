from django.db import transaction

from billing import credits
from billing.models import LedgerEntry
from bookings.models import Booking, WaitlistEntry
from core import clock
from core.emails import send_email
from core.errors import ApiError
from studio.models import StudioClass


def _lock_class(class_id: int) -> StudioClass:
    c = StudioClass.objects.select_for_update().filter(pk=class_id).first()
    if c is None:
        raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
    return c


def _class_ctx(c: StudioClass) -> dict:
    return {"cls": c, "when": clock.format_vi(c.starts_at)}


def book(user, class_id: int) -> Booking:
    """Book one spot. The class row lock serializes bookings per class; the credit account
    row lock (taken after it) serializes balance changes per member."""
    with transaction.atomic():
        c = _lock_class(class_id)
        now = clock.now()
        if c.status == StudioClass.Status.CANCELLED:
            raise ApiError(409, "CLASS_CANCELLED", "Lớp đã bị hủy.")
        if c.starts_at <= now:
            raise ApiError(409, "CLASS_STARTED", "Lớp đã bắt đầu.")
        active = c.bookings.filter(status=Booking.Status.BOOKED)
        if active.filter(user=user).exists():
            raise ApiError(409, "ALREADY_BOOKED", "Bạn đã đặt lớp này.")
        if active.count() >= c.capacity:
            raise ApiError(409, "CLASS_FULL", "Lớp đã hết chỗ.")
        booking = Booking.objects.create(
            user=user, studio_class=c, credits_paid=c.credit_cost, created_at=now
        )
        credits.apply(
            user.id, -c.credit_cost, LedgerEntry.Reason.BOOKING, f"booking:{booking.id}", now
        )
        WaitlistEntry.objects.filter(
            user=user, studio_class=c, status=WaitlistEntry.Status.WAITING
        ).update(status=WaitlistEntry.Status.CLOSED, ended_at=now)
    send_email("booking_confirmed", user.email, {"user": user, **_class_ctx(c)})
    return booking


def cancel_booking(user, booking_id: int) -> Booking:
    with transaction.atomic():
        class_id = (
            Booking.objects.filter(pk=booking_id, user=user)
            .values_list("studio_class_id", flat=True)
            .first()
        )
        if class_id is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lượt đặt.")
        c = _lock_class(class_id)
        booking = Booking.objects.select_for_update().get(pk=booking_id)
        now = clock.now()
        if booking.status != Booking.Status.BOOKED:
            raise ApiError(409, "ALREADY_CANCELLED", "Lượt đặt đã được hủy.")
        if c.starts_at <= now:
            raise ApiError(409, "CLASS_STARTED", "Lớp đã bắt đầu, không thể hủy.")
        booking.status = Booking.Status.CANCELLED
        booking.cancelled_at = now
        booking.cancel_reason = Booking.CancelReason.MEMBER
        booking.save(update_fields=["status", "cancelled_at", "cancel_reason"])
        from bookings import waitlist

        promoted_emails = waitlist.promote(c, now, lock_user_ids=[user.id])
        credits.apply(
            user.id,
            booking.credits_paid,
            LedgerEntry.Reason.BOOKING_REFUND,
            f"booking:{booking.id}",
            now,
        )
    booking.studio_class = c
    send_email("booking_cancelled", user.email, {"user": user, **_class_ctx(c), "booking": booking})
    waitlist.send_all(promoted_emails)
    return booking


def cancel_class(class_id: int) -> StudioClass:
    """Cancel a class, refund every booked member and notify them."""
    with transaction.atomic():
        c = _lock_class(class_id)
        now = clock.now()
        if c.status == StudioClass.Status.CANCELLED:
            raise ApiError(409, "CLASS_CANCELLED", "Lớp đã bị hủy.")
        if c.starts_at <= now:
            raise ApiError(409, "CLASS_STARTED", "Lớp đã bắt đầu.")
        bookings = list(
            Booking.objects.select_for_update(of=("self",))
            .select_related("user")
            .filter(studio_class=c, status=Booking.Status.BOOKED)
            .order_by("user_id")
        )
        for b in bookings:
            b.status = Booking.Status.CANCELLED
            b.cancelled_at = now
            b.cancel_reason = Booking.CancelReason.CLASS_CANCELLED
            b.save(update_fields=["status", "cancelled_at", "cancel_reason"])
            credits.apply(
                b.user_id,
                b.credits_paid,
                LedgerEntry.Reason.CLASS_CANCELLED_REFUND,
                f"booking:{b.id}",
                now,
            )
        c.status = StudioClass.Status.CANCELLED
        c.cancelled_at = now
        c.save(update_fields=["status", "cancelled_at"])
        WaitlistEntry.objects.filter(
            studio_class=c, status=WaitlistEntry.Status.WAITING
        ).update(status=WaitlistEntry.Status.CLOSED, ended_at=now)
    for b in bookings:
        send_email("class_cancelled", b.user.email, {"user": b.user, **_class_ctx(c), "booking": b})
    return c


def member_bookings(user):
    return (
        Booking.objects.filter(user=user)
        .select_related("studio_class", "studio_class__instructor")
        .order_by("-studio_class__starts_at", "-id")
    )
