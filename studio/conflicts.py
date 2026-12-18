from datetime import datetime, timedelta

from django.db.models import DurationField, ExpressionWrapper, F

from accounts.models import User
from core.errors import ApiError
from studio.models import StudioClass, class_ends_at


def _lock_instructors(instructor_ids):
    list(
        User.objects.select_for_update(no_key=True)
        .filter(pk__in=instructor_ids)
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def _scheduled_overlap(instructor_id, starts_at, ends_at, exclude_class_ids):
    duration = ExpressionWrapper(
        timedelta(minutes=1) * F("duration_minutes"), output_field=DurationField()
    )
    return (
        StudioClass.objects.filter(
            instructor_id=instructor_id, status=StudioClass.Status.SCHEDULED, starts_at__lt=ends_at
        )
        .exclude(pk__in=exclude_class_ids)
        .alias(ends_at_db=F("starts_at") + duration)
        .filter(ends_at_db__gt=starts_at)
        .exists()
    )


def _raise_instructor_conflict():
    raise ApiError(409, "INSTRUCTOR_CONFLICT", "Giảng viên đã có lớp trùng giờ.")


def check_instructor_overlap(
    instructor_id: int,
    starts_at: datetime,
    duration_minutes: int,
    *,
    exclude_class_id: int | None = None,
) -> None:
    """Call in the same transaction as the class write."""
    _lock_instructors([instructor_id])
    ends_at = class_ends_at(starts_at, duration_minutes)
    excluded = [exclude_class_id] if exclude_class_id is not None else []
    if _scheduled_overlap(instructor_id, starts_at, ends_at, excluded):
        _raise_instructor_conflict()


def check_occurrences(classes, *, skip_conflicts=False):
    """Validate proposed rows together in the transaction that writes them."""
    _lock_instructors({cls.instructor_id for cls in classes})
    excluded = [cls.pk for cls in classes if cls.pk is not None]
    last_end = {}
    accepted = []
    skipped = []
    for cls in sorted(classes, key=lambda cls: cls.starts_at):
        starts_at, ends_at = cls.starts_at, cls.ends_at
        instructor_id = cls.instructor_id
        previous_end = last_end.get(instructor_id)
        if (previous_end is not None and starts_at < previous_end) or _scheduled_overlap(
            instructor_id, starts_at, ends_at, excluded
        ):
            if not skip_conflicts:
                _raise_instructor_conflict()
            skipped.append(cls)
            continue
        last_end[instructor_id] = ends_at
        accepted.append(cls)
    return accepted, skipped
