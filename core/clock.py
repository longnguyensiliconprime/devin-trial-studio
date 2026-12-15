"""The app clock. All business rules and jobs must read time from here."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

WEEKDAYS_VI = ["Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy", "Chủ Nhật"]


def now() -> datetime:
    if settings.TEST_HOOKS:
        from core.models import ClockOverride

        override = ClockOverride.objects.filter(pk=1).values_list("now", flat=True).first()
        if override is not None:
            return override
    return timezone.now()


def set_override(value: datetime | None) -> None:
    from core.models import ClockOverride

    ClockOverride.objects.update_or_create(pk=1, defaults={"now": value})


def studio_tz() -> ZoneInfo:
    return ZoneInfo(settings.STUDIO_TIMEZONE)


def to_studio(dt: datetime) -> datetime:
    return dt.astimezone(studio_tz())


def today() -> date:
    return to_studio(now()).date()


def iso(dt: datetime | None) -> str | None:
    return to_studio(dt).isoformat() if dt else None


def format_vi(dt: datetime) -> str:
    """Format like "Thứ Bảy, 14/03/2026 lúc 07:00" in the studio timezone."""
    local = to_studio(dt)
    return f"{WEEKDAYS_VI[local.weekday()]}, {local:%d/%m/%Y} lúc {local:%H:%M}"
