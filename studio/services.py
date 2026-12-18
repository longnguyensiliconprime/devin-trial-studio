from copy import copy
from datetime import date, datetime, time, timedelta

from django.db import transaction
from django.db.models import Count, Q

from bookings.models import RESERVED_BOOKING_STATUSES
from core import clock
from core.errors import ApiError
from studio import changes, conflicts
from studio.models import StudioClass
from studio.serializers import FIELD_MAP

MAX_RANGE_DAYS = 62


def with_counts(qs=None):
    qs = qs if qs is not None else StudioClass.objects.all()
    return qs.select_related("instructor").annotate(
        booked_count=Count(
            "bookings", filter=Q(bookings__status__in=RESERVED_BOOKING_STATUSES), distinct=True
        ),
        offered_count=Count(
            "waitlist_entries",
            filter=Q(
                waitlist_entries__status="waiting",
                waitlist_entries__offer_expires_at__isnull=False,
            ),
            distinct=True,
        ),
    )


def day_range(start: date, end: date) -> tuple[datetime, datetime]:
    tz = clock.studio_tz()
    return (
        datetime.combine(start, time.min, tzinfo=tz),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=tz),
    )


def parse_range(raw_from: str | None, raw_to: str | None) -> tuple[date, date]:
    fields = {}
    today = clock.today()
    try:
        start = date.fromisoformat(raw_from) if raw_from else today
    except ValueError:
        fields["from"] = "YYYY-MM-DD"
    try:
        end = date.fromisoformat(raw_to) if raw_to else None
    except ValueError:
        fields["to"] = "YYYY-MM-DD"
    if not fields:
        end = end or start + timedelta(days=6)
        if end < start:
            fields["to"] = "must not be before from"
        elif (end - start).days >= MAX_RANGE_DAYS:
            fields["to"] = f"range is limited to {MAX_RANGE_DAYS} days"
    if fields:
        raise ApiError(422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ.", fields)
    return start, end


def classes_between(start: date, end: date):
    lo, hi = day_range(start, end)
    return with_counts().filter(starts_at__gte=lo, starts_at__lt=hi).order_by("starts_at", "id")


def create_class(data: dict) -> StudioClass:
    with transaction.atomic():
        c = StudioClass(**{FIELD_MAP[k]: v for k, v in data.items()})
        conflicts.check_instructor_overlap(c.instructor_id, c.starts_at, c.duration_minutes)
        c.save()
    return c


def update_class(class_id: int, data: dict) -> StudioClass:
    from bookings import waitlist

    with transaction.atomic():
        c = StudioClass.objects.select_for_update().filter(pk=class_id).first()
        if c is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
        if c.status == StudioClass.Status.CANCELLED:
            raise ApiError(409, "CLASS_CANCELLED", "Lớp đã bị hủy.")
        booked = c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES).count()
        offered = c.waitlist_entries.filter(
            status="waiting", offer_expires_at__isnull=False
        ).count()
        if "capacity" in data and data["capacity"] < booked + offered:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "Dữ liệu không hợp lệ.",
                {"capacity": f"Đã có {booked + offered} người đặt hoặc đang giữ chỗ."},
            )
        before = copy(c)
        for key, value in data.items():
            setattr(c, FIELD_MAP[key], value)
        if (c.instructor_id, c.starts_at, c.duration_minutes) != (
            before.instructor_id,
            before.starts_at,
            before.duration_minutes,
        ):
            conflicts.check_instructor_overlap(
                c.instructor_id, c.starts_at, c.duration_minutes, exclude_class_id=c.id
            )
        c.save()
        now = clock.now()
        change_emails = changes.record_change(before, c, now)
        promoted_emails = []
        if c.capacity > before.capacity:
            promoted_emails = waitlist.promote(c, now)
    changes.send_change_emails(change_emails)
    waitlist.send_all(promoted_emails)
    return c


def delete_class(class_id: int) -> None:
    with transaction.atomic():
        c = StudioClass.objects.select_for_update().filter(pk=class_id).first()
        if c is None:
            raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
        if c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES).exists():
            raise ApiError(
                409, "CLASS_HAS_BOOKINGS", "Lớp đã có người đặt, hãy hủy lớp thay vì xóa."
            )
        c.delete()


def instructor_upcoming(instructor):
    now = clock.now()
    qs = with_counts(StudioClass.objects.filter(instructor=instructor))
    qs = qs.filter(starts_at__gte=now - timedelta(minutes=240)).order_by("starts_at", "id")
    return [c for c in qs if c.ends_at > now]


def instructor_attendance_visible(instructor):
    now = clock.now()
    qs = with_counts(StudioClass.objects.filter(instructor=instructor))
    qs = qs.filter(starts_at__gte=now - timedelta(hours=24, minutes=240)).order_by(
        "starts_at", "id"
    )
    return [c for c in qs if c.ends_at + timedelta(hours=24) > now]
