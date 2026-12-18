from django.db import transaction
from django.db.models import Count, IntegerField, OuterRef, Subquery

from accounts.calendar import booking_attachments
from billing import credits
from billing.models import LedgerEntry
from bookings.models import RESERVED_BOOKING_STATUSES, Booking, WaitlistEntry
from bookings.services import (
    WAITLIST_OFFER_BEFORE_START,
    WAITLIST_OFFER_DURATION,
    _class_ctx,
    _lock_class,
    _lock_user,
    _lock_users,
    active_suspension,
    held_offer_count,
    raise_if_suspended,
)
from core import clock
from core.emails import send_email
from core.errors import ApiError
from studio.models import StudioClass


def with_position(qs):
    earlier = (
        WaitlistEntry.objects.filter(
            studio_class_id=OuterRef("studio_class_id"),
            status=WaitlistEntry.Status.WAITING,
            id__lte=OuterRef("id"),
        )
        .order_by()
        .values("studio_class_id")
        .annotate(count=Count("id"))
        .values("count")
    )
    return qs.annotate(position=Subquery(earlier, output_field=IntegerField()))


def entry_with_position(entry: WaitlistEntry) -> WaitlistEntry:
    return with_position(WaitlistEntry.objects.filter(pk=entry.pk)).get()


def join(user, class_id: int) -> WaitlistEntry:
    with transaction.atomic():
        c = _lock_class(class_id)
        now = clock.now()
        if c.status == StudioClass.Status.CANCELLED:
            raise ApiError(409, "CLASS_CANCELLED", "Lớp đã bị hủy.")
        if c.starts_at <= now:
            raise ApiError(409, "CLASS_STARTED", "Lớp đã bắt đầu.")
        active = c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES)
        if active.filter(user=user).exists():
            raise ApiError(409, "ALREADY_BOOKED", "Bạn đã đặt lớp này.")
        if c.waitlist_entries.filter(user=user, status=WaitlistEntry.Status.WAITING).exists():
            raise ApiError(
                409, "ALREADY_WAITLISTED", "Bạn đã ở trong danh sách chờ của lớp này."
            )
        if active.count() + held_offer_count(c) < c.capacity:
            raise ApiError(409, "CLASS_NOT_FULL", "Lớp vẫn còn chỗ, hãy đặt lớp trực tiếp.")
        entry = WaitlistEntry.objects.create(user=user, studio_class=c, created_at=now)
    return entry_with_position(entry)


def leave(user, entry_id: int) -> WaitlistEntry:
    emails = []
    with transaction.atomic():
        class_id = (
            WaitlistEntry.objects.filter(pk=entry_id, user=user)
            .values_list("studio_class_id", flat=True)
            .first()
        )
        if class_id is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lượt chờ.")
        c = _lock_class(class_id)
        entry = WaitlistEntry.objects.select_for_update().filter(pk=entry_id, user=user).first()
        if entry is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lượt chờ.")
        if entry.status != WaitlistEntry.Status.WAITING:
            raise ApiError(409, "NOT_WAITLISTED", "Bạn không còn trong danh sách chờ.")
        now = clock.now()
        had_active_offer = entry.offer_expires_at is not None
        entry.status = WaitlistEntry.Status.LEFT
        entry.ended_at = now
        entry.offer_expires_at = None
        entry.save(update_fields=["status", "ended_at", "offer_expires_at"])
        entry.studio_class = c
        entry.position = None
        if had_active_offer:
            emails = promote(c, now, force_offer=True)
    send_all(emails)
    return entry


def member_entries(user):
    return with_position(
        WaitlistEntry.objects.filter(user=user, status=WaitlistEntry.Status.WAITING)
        .select_related("studio_class", "studio_class__instructor")
        .order_by("studio_class__starts_at", "id")
    )


def class_line(class_or_id) -> list[WaitlistEntry]:
    class_id = class_or_id.id if isinstance(class_or_id, StudioClass) else class_or_id
    return list(
        with_position(
            WaitlistEntry.objects.filter(
                studio_class_id=class_id, status=WaitlistEntry.Status.WAITING
            )
            .select_related("user")
            .order_by("id")
        )
    )


def promote(c: StudioClass, now, lock_user_ids=(), force_offer=False) -> list:
    """Promote waiting members into newly free spots. The caller must hold the class row lock."""
    if c.status != StudioClass.Status.SCHEDULED or c.starts_at <= now:
        return []
    entries = list(
        WaitlistEntry.objects.select_for_update(of=("self",))
        .select_related("user")
        .filter(studio_class=c, status=WaitlistEntry.Status.WAITING)
        .order_by("id")
    )
    if not entries:
        return []
    user_ids = sorted({e.user_id for e in entries})
    _lock_users(user_ids)
    accounts = credits.lock_accounts([*lock_user_ids, *user_ids])
    now = clock.now()
    if c.starts_at <= now:
        return []
    free = (
        c.capacity
        - c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES).count()
        - held_offer_count(c)
    )
    emails = []
    for entry in entries:
        if free <= 0:
            break
        if entry.offer_expires_at is not None:
            continue
        user = entry.user
        ctx = {"user": user, **_class_ctx(c)}
        if active_suspension(user.id, now):
            continue
        if accounts[user.id].balance < c.credit_cost:
            noticed = WaitlistEntry.objects.filter(
                user=user, studio_class=c, credit_notice_sent_at__isnull=False
            ).exists()
            if not noticed:
                entry.credit_notice_sent_at = now
                entry.save(update_fields=["credit_notice_sent_at"])
                emails.append(("waitlist_insufficient_credits", user, ctx))
            continue
        if force_offer or c.starts_at - now <= WAITLIST_OFFER_BEFORE_START:
            entry.offered_at = now
            entry.offer_expires_at = now + WAITLIST_OFFER_DURATION
            entry.save(update_fields=["offered_at", "offer_expires_at"])
            emails.append(
                (
                    "waitlist_offer",
                    user,
                    {
                        **ctx,
                        "entry_id": entry.id,
                        "expires": clock.format_vi(entry.offer_expires_at),
                    },
                )
            )
            free -= 1
            continue
        booking = Booking.objects.create(
            user=user, studio_class=c, credits_paid=c.credit_cost, created_at=now
        )
        credits.apply(
            user.id, -c.credit_cost, LedgerEntry.Reason.BOOKING, f"booking:{booking.id}", now
        )
        entry.status = WaitlistEntry.Status.PROMOTED
        entry.booking = booking
        entry.ended_at = now
        entry.save(update_fields=["status", "booking", "ended_at"])
        emails.append(("booking_confirmed", user, {**ctx, "booking": booking}))
        emails.append(("waitlist_promoted", user, ctx))
        free -= 1
    return emails


def accept(user, entry_id: int) -> Booking:
    with transaction.atomic():
        class_id = (
            WaitlistEntry.objects.filter(pk=entry_id, user=user)
            .values_list("studio_class_id", flat=True)
            .first()
        )
        if class_id is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lượt chờ.")
        c = _lock_class(class_id)
        entry = WaitlistEntry.objects.select_for_update().filter(pk=entry_id, user=user).first()
        if entry is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lượt chờ.")
        now = clock.now()
        if entry.offer_expires_at is not None and entry.offer_expires_at <= now:
            raise ApiError(409, "OFFER_EXPIRED", "Lượt xác nhận chỗ trống đã hết hạn.")
        if c.status == StudioClass.Status.CANCELLED:
            raise ApiError(409, "CLASS_CANCELLED", "Lớp đã bị hủy.")
        if c.starts_at <= now:
            raise ApiError(409, "CLASS_STARTED", "Lớp đã bắt đầu.")
        if entry.status != WaitlistEntry.Status.WAITING:
            if entry.offer_expired_at is not None:
                raise ApiError(409, "OFFER_EXPIRED", "Lượt xác nhận chỗ trống đã hết hạn.")
            raise ApiError(409, "NOT_WAITLISTED", "Bạn không còn trong danh sách chờ.")
        if entry.offer_expires_at is None:
            raise ApiError(409, "NO_ACTIVE_OFFER", "Lượt chờ này chưa có chỗ trống để xác nhận.")
        _lock_user(user.id)
        raise_if_suspended(user.id, now)
        reserved = c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES).count()
        if reserved + held_offer_count(c) > c.capacity:
            raise ApiError(409, "CLASS_FULL", "Lớp đã hết chỗ.")
        booking = Booking.objects.create(
            user=user, studio_class=c, credits_paid=c.credit_cost, created_at=now
        )
        credits.apply(
            user.id, -c.credit_cost, LedgerEntry.Reason.BOOKING, f"booking:{booking.id}", now
        )
        entry.status = WaitlistEntry.Status.PROMOTED
        entry.booking = booking
        entry.ended_at = now
        entry.offer_expires_at = None
        entry.save(update_fields=["status", "booking", "ended_at", "offer_expires_at"])
    booking.studio_class = c
    send_email(
        "booking_confirmed",
        user.email,
        {"user": user, **_class_ctx(c)},
        attachments=booking_attachments(booking),
    )
    return booking


def expire_offer(entry_id: int, now) -> list | None:
    with transaction.atomic():
        class_id = (
            WaitlistEntry.objects.filter(pk=entry_id)
            .values_list("studio_class_id", flat=True)
            .first()
        )
        if class_id is None:
            return None
        c = _lock_class(class_id)
        entry = WaitlistEntry.objects.select_for_update().filter(pk=entry_id).first()
        if (
            entry is None
            or entry.status != WaitlistEntry.Status.WAITING
            or entry.offer_expires_at is None
            or entry.offer_expires_at > now
        ):
            return None
        entry.status = WaitlistEntry.Status.CLOSED
        entry.ended_at = now
        entry.offer_expired_at = now
        entry.offer_expires_at = None
        entry.save(update_fields=["status", "ended_at", "offer_expired_at", "offer_expires_at"])
        return promote(c, now, force_offer=True)


def send_all(emails) -> None:
    for kind, user, ctx in emails:
        if kind == "booking_confirmed":
            send_email(kind, user.email, ctx, attachments=booking_attachments(ctx["booking"]))
            continue
        ok = send_email(kind, user.email, ctx)
        if not ok and kind == "waitlist_insufficient_credits":
            # The entry was marked as noticed inside the freeing transaction so concurrent
            # freeings cannot duplicate the email. Clear it again so a later freeing retries.
            WaitlistEntry.objects.filter(
                user=user, studio_class=ctx["cls"], credit_notice_sent_at__isnull=False
            ).update(credit_notice_sent_at=None)
