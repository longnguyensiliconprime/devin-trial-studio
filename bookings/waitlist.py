from django.db import transaction
from django.db.models import Count, IntegerField, OuterRef, Subquery

from billing import credits
from billing.models import LedgerEntry
from bookings.models import RESERVED_BOOKING_STATUSES, Booking, WaitlistEntry
from bookings.services import _class_ctx, _lock_class, active_suspension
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
        if active.count() < c.capacity:
            raise ApiError(409, "CLASS_NOT_FULL", "Lớp vẫn còn chỗ, hãy đặt lớp trực tiếp.")
        entry = WaitlistEntry.objects.create(user=user, studio_class=c, created_at=now)
    return entry_with_position(entry)


def leave(user, entry_id: int) -> WaitlistEntry:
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
        entry.status = WaitlistEntry.Status.LEFT
        entry.ended_at = clock.now()
        entry.save(update_fields=["status", "ended_at"])
        entry.studio_class = c
        entry.position = None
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


def promote(c: StudioClass, now, lock_user_ids=()) -> list:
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
    accounts = credits.lock_accounts([*lock_user_ids, *user_ids])
    now = clock.now()
    if c.starts_at <= now:
        return []
    free = c.capacity - c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES).count()
    emails = []
    for entry in entries:
        if free <= 0:
            break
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
        emails.append(("booking_confirmed", user, ctx))
        emails.append(("waitlist_promoted", user, ctx))
        free -= 1
    return emails


def send_all(emails) -> None:
    for kind, user, ctx in emails:
        ok = send_email(kind, user.email, ctx)
        if not ok and kind == "waitlist_insufficient_credits":
            # The entry was marked as noticed inside the freeing transaction so concurrent
            # freeings cannot duplicate the email. Clear it again so a later freeing retries.
            WaitlistEntry.objects.filter(
                user=user, studio_class=ctx["cls"], credit_notice_sent_at__isnull=False
            ).update(credit_notice_sent_at=None)
