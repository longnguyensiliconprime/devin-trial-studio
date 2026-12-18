from datetime import timedelta

from django.db import transaction

from accounts.calendar import booking_attachments
from accounts.models import Role, User
from billing import credits
from billing.models import LedgerEntry
from bookings.models import (
    RESERVED_BOOKING_STATUSES,
    Booking,
    MemberSuspension,
    ScheduleChangeGrace,
    WaitlistEntry,
)
from core import clock
from core.emails import send_email
from core.errors import ApiError
from studio.models import StudioClass

FULL_REFUND_NOTICE = timedelta(hours=24)
PARTIAL_REFUND_NOTICE = timedelta(hours=2)
WAITLIST_OFFER_BEFORE_START = timedelta(hours=2)
WAITLIST_OFFER_DURATION = timedelta(minutes=30)
ATTENDANCE_BEFORE_START = timedelta(minutes=15)
ATTENDANCE_AFTER_END = timedelta(hours=24)
NO_SHOW_WINDOW = timedelta(days=30)
SUSPENSION_DURATION = timedelta(days=7)


def _lock_class(class_id: int) -> StudioClass:
    c = StudioClass.objects.select_for_update().filter(pk=class_id).first()
    if c is None:
        raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
    return c


def _lock_user(user_id: int) -> User:
    return User.objects.select_for_update(no_key=True).get(pk=user_id)


def _lock_users(user_ids) -> None:
    for user_id in sorted(set(user_ids)):
        _lock_user(user_id)


def _class_ctx(c: StudioClass) -> dict:
    return {"cls": c, "when": clock.format_vi(c.starts_at)}


def attendance_window_open(c: StudioClass, now) -> bool:
    return c.starts_at - ATTENDANCE_BEFORE_START <= now < c.ends_at + ATTENDANCE_AFTER_END


def active_suspension(user_id: int, now) -> MemberSuspension | None:
    return MemberSuspension.objects.filter(user_id=user_id, ends_at__gt=now).first()


def held_offer_count(c: StudioClass) -> int:
    return c.waitlist_entries.filter(
        status=WaitlistEntry.Status.WAITING, offer_expires_at__isnull=False
    ).count()


def cancellation_refund(credits_paid: int, starts_at, now) -> int:
    notice = starts_at - now
    if notice >= FULL_REFUND_NOTICE:
        return credits_paid
    if notice >= PARTIAL_REFUND_NOTICE:
        return credits_paid // 2
    return 0


def booking_cancellation_refund(booking: Booking, c: StudioClass, now) -> tuple[int, str]:
    if ScheduleChangeGrace.objects.filter(
        user_id=booking.user_id, studio_class=c, free_cancel_until__gt=now
    ).exists():
        return booking.credits_paid, Booking.RefundReason.SCHEDULE_CHANGED
    return cancellation_refund(booking.credits_paid, c.starts_at, now), ""


def cancellation_refund_note(refund: int, credits_paid: int, starts_at, now) -> str:
    if refund == credits_paid:
        return f"{refund} buổi đã được hoàn lại vào tài khoản của bạn."
    if starts_at - now >= PARTIAL_REFUND_NOTICE:
        return f"{refund}/{credits_paid} buổi đã được hoàn lại theo chính sách hủy lớp."
    return "Vì bạn hủy trong vòng 2 giờ trước giờ bắt đầu, số buổi đã dùng sẽ không được hoàn lại."


def raise_if_suspended(user_id: int, now) -> None:
    suspension = active_suspension(user_id, now)
    if suspension:
        raise ApiError(
            409,
            "BOOKING_SUSPENDED",
            "Tài khoản của bạn đang tạm khóa đặt lớp.",
            extra={"suspendedUntil": clock.iso(suspension.ends_at)},
        )


def book(user, class_id: int) -> Booking:
    """Book one spot. The class row lock serializes bookings per class; the credit account
    row lock (taken after it) serializes balance changes per member."""
    with transaction.atomic():
        c = _lock_class(class_id)
        _lock_user(user.id)
        now = clock.now()
        if c.status == StudioClass.Status.CANCELLED:
            raise ApiError(409, "CLASS_CANCELLED", "Lớp đã bị hủy.")
        if c.starts_at <= now:
            raise ApiError(409, "CLASS_STARTED", "Lớp đã bắt đầu.")
        active = c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES)
        if active.filter(user=user).exists():
            raise ApiError(409, "ALREADY_BOOKED", "Bạn đã đặt lớp này.")
        raise_if_suspended(user.id, now)
        if active.count() + held_offer_count(c) >= c.capacity:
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
    send_email(
        "booking_confirmed",
        user.email,
        {"user": user, **_class_ctx(c)},
        attachments=booking_attachments(booking),
    )
    return booking


def cancel_booking(user, booking_id: int, expected_refund: int | None = None) -> Booking:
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
        if booking.status in (Booking.Status.CANCELLED, Booking.Status.LATE_CANCELLED):
            raise ApiError(409, "ALREADY_CANCELLED", "Lượt đặt đã được hủy.")
        if booking.status != Booking.Status.BOOKED:
            raise ApiError(409, "BOOKING_NOT_ACTIVE", "Lượt đặt này không còn hiệu lực.")
        if c.starts_at <= now:
            raise ApiError(409, "CLASS_STARTED", "Lớp đã bắt đầu, không thể hủy.")
        refund, refund_reason = booking_cancellation_refund(booking, c, now)
        if expected_refund is not None and refund < expected_refund:
            raise ApiError(
                409,
                "REFUND_CHANGED",
                "Số buổi hoàn đã thay đổi, vui lòng xác nhận lại.",
                extra={"refundedCredits": refund},
            )
        booking.status = (
            Booking.Status.LATE_CANCELLED
            if refund < booking.credits_paid
            else Booking.Status.CANCELLED
        )
        booking.cancelled_at = now
        booking.cancel_reason = Booking.CancelReason.MEMBER
        booking.refunded_credits = refund
        booking.refund_reason = refund_reason
        booking.save(
            update_fields=[
                "status", "cancelled_at", "cancel_reason", "refunded_credits", "refund_reason"
            ]
        )
        from bookings import waitlist

        promoted_emails = waitlist.promote(c, now, lock_user_ids=[user.id])
        if refund:
            credits.apply(
                user.id,
                refund,
                LedgerEntry.Reason.BOOKING_REFUND,
                f"booking:{booking.id}",
                now,
            )
    booking.studio_class = c
    send_email(
        "booking_cancelled",
        user.email,
        {
            "user": user,
            **_class_ctx(c),
            "booking": booking,
            "refund_note": cancellation_refund_note(
                refund, booking.credits_paid, c.starts_at, now
            ),
        },
    )
    waitlist.send_all(promoted_emails)
    return booking


def suspension_supported_at_start(suspension: MemberSuspension) -> bool:
    since = suspension.starts_at - NO_SHOW_WINDOW
    return (
        Booking.objects.filter(
            user_id=suspension.user_id,
            status=Booking.Status.NO_SHOW,
            attendance_marked_at__gte=since,
            attendance_marked_at__lte=suspension.starts_at,
        ).count()
        >= 3
    )


def reconcile_suspension_after_cancelled_no_show(user_id: int, now) -> None:
    suspension = MemberSuspension.objects.filter(user_id=user_id).first()
    if suspension is None or suspension.ends_at <= now:
        return
    if not suspension_supported_at_start(suspension):
        suspension.delete()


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
            .filter(studio_class=c, status__in=RESERVED_BOOKING_STATUSES)
            .order_by("user_id")
        )
        no_show_user_ids = {b.user_id for b in bookings if b.status == Booking.Status.NO_SHOW}
        _lock_users(b.user_id for b in bookings)
        for b in bookings:
            b.status = Booking.Status.CANCELLED
            b.cancelled_at = now
            b.cancel_reason = Booking.CancelReason.CLASS_CANCELLED
            b.refunded_credits = b.credits_paid
            b.save(update_fields=["status", "cancelled_at", "cancel_reason", "refunded_credits"])
            credits.apply(
                b.user_id,
                b.credits_paid,
                LedgerEntry.Reason.CLASS_CANCELLED_REFUND,
                f"booking:{b.id}",
                now,
            )
        for user_id in sorted(no_show_user_ids):
            reconcile_suspension_after_cancelled_no_show(user_id, now)
        c.status = StudioClass.Status.CANCELLED
        c.cancelled_at = now
        c.save(update_fields=["status", "cancelled_at"])
        WaitlistEntry.objects.filter(
            studio_class=c, status=WaitlistEntry.Status.WAITING
        ).update(status=WaitlistEntry.Status.CLOSED, ended_at=now)
    for b in bookings:
        send_email("class_cancelled", b.user.email, {"user": b.user, **_class_ctx(c), "booking": b})
    return c


def _apply_no_show_penalty(user_id: int, now) -> MemberSuspension | None:
    _lock_user(user_id)
    since = now - NO_SHOW_WINDOW
    no_shows = Booking.objects.filter(
        user_id=user_id,
        status=Booking.Status.NO_SHOW,
        attendance_marked_at__gte=since,
        attendance_marked_at__lte=now,
    ).count()
    if no_shows < 3:
        return None
    suspension = MemberSuspension.objects.filter(user_id=user_id).first()
    if suspension and suspension.ends_at > now:
        return None
    ends_at = now + SUSPENSION_DURATION
    if suspension:
        suspension.starts_at = now
        suspension.ends_at = ends_at
        suspension.email_sent_at = None
        suspension.save(update_fields=["starts_at", "ends_at", "email_sent_at"])
    else:
        suspension = MemberSuspension.objects.create(
            user_id=user_id, starts_at=now, ends_at=ends_at
        )
    return suspension


def deliver_suspension_email(suspension: MemberSuspension) -> bool:
    """Send the suspension notice at most once, retrying later if SMTP fails."""
    now = clock.now()
    claimed = MemberSuspension.objects.filter(
        pk=suspension.pk, email_sent_at__isnull=True
    ).update(email_sent_at=now)
    if not claimed:
        return False
    user = User.objects.get(pk=suspension.user_id)
    ok = send_email(
        "booking_suspension",
        user.email,
        {"user": user, "until": clock.format_vi(suspension.ends_at)},
    )
    if not ok:
        MemberSuspension.objects.filter(pk=suspension.pk).update(email_sent_at=None)
    return ok


def mark_attendance(actor, class_id: int, booking_id: int, status: str) -> Booking:
    if status not in (Booking.Status.ATTENDED, Booking.Status.NO_SHOW):
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Dữ liệu không hợp lệ.",
            {"status": "Chỉ nhận attended hoặc no_show."},
        )
    suspension = None
    with transaction.atomic():
        c = _lock_class(class_id)
        if actor.role not in (Role.ADMIN, Role.INSTRUCTOR):
            raise ApiError(403, "FORBIDDEN", "Bạn không có quyền thực hiện thao tác này.")
        if actor.role == Role.INSTRUCTOR and c.instructor_id != actor.id:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
        booking = Booking.objects.select_for_update().filter(pk=booking_id, studio_class=c).first()
        if booking is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lượt đặt.")
        _lock_user(booking.user_id)
        now = clock.now()
        if not attendance_window_open(c, now):
            raise ApiError(
                409,
                "ATTENDANCE_WINDOW_CLOSED",
                "Chưa đến hoặc đã qua thời gian điểm danh của lớp này.",
            )
        if booking.status in (Booking.Status.ATTENDED, Booking.Status.NO_SHOW):
            raise ApiError(409, "ATTENDANCE_ALREADY_MARKED", "Lượt đặt này đã được điểm danh.")
        if booking.status != Booking.Status.BOOKED:
            raise ApiError(409, "BOOKING_NOT_ACTIVE", "Lượt đặt này không còn hiệu lực.")
        booking.status = status
        booking.attendance_marked_at = now
        booking.attendance_marked_by = actor
        booking.save(update_fields=["status", "attendance_marked_at", "attendance_marked_by"])
        if status == Booking.Status.NO_SHOW:
            suspension = _apply_no_show_penalty(booking.user_id, now)
    if suspension:
        deliver_suspension_email(suspension)
    booking.studio_class = c
    return booking


def lift_suspension(member_id: int) -> dict:
    with transaction.atomic():
        member = (
            User.objects.select_for_update(no_key=True)
            .filter(pk=member_id, role=Role.MEMBER)
            .first()
        )
        if member is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy học viên.")
        deleted, _ = MemberSuspension.objects.filter(user=member).delete()
        if not deleted:
            raise ApiError(404, "NOT_FOUND", "Học viên không bị khóa đặt lớp.")
    return {"status": "ok"}


def member_bookings(user):
    return (
        Booking.objects.filter(user=user)
        .select_related("studio_class", "studio_class__instructor")
        .order_by("-studio_class__starts_at", "-id")
    )
