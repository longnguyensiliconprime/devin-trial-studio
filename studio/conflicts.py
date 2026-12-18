from datetime import datetime, timedelta

from django.db.models import DurationField, ExpressionWrapper, F

from accounts.models import User
from core.errors import ApiError
from studio.models import StudioClass, class_ends_at


def check_instructor_overlap(
    instructor_id: int,
    starts_at: datetime,
    duration_minutes: int,
    *,
    exclude_class_id: int | None = None,
) -> None:
    """Call in the same transaction as the class write."""
    User.objects.select_for_update(no_key=True).get(pk=instructor_id)
    ends_at = class_ends_at(starts_at, duration_minutes)
    duration = ExpressionWrapper(
        timedelta(minutes=1) * F("duration_minutes"), output_field=DurationField()
    )
    conflicts = (
        StudioClass.objects.filter(
            instructor_id=instructor_id, status=StudioClass.Status.SCHEDULED, starts_at__lt=ends_at
        )
        .exclude(pk=exclude_class_id)
        .alias(ends_at_db=F("starts_at") + duration)
        .filter(ends_at_db__gt=starts_at)
    )
    if conflicts.exists():
        raise ApiError(409, "INSTRUCTOR_CONFLICT", "Giảng viên đã có lớp trùng giờ.")
