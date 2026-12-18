from datetime import UTC
from email.mime.text import MIMEText

from django.conf import settings
from django.http import Http404, HttpResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.models import CalendarToken, Role, hash_token, new_raw_token
from bookings.models import RESERVED_BOOKING_STATUSES, Booking
from core import clock
from core.permissions import IsMember
from studio.models import StudioClass

CALENDAR_MIME_TYPE = "text/calendar"
CALENDAR_METHOD = "PUBLISH"


def _utc_stamp(value):
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _escape_text(value):
    return (
        value.replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def _fold_line(line):
    chunks = []
    size = start = 0
    for end, char in enumerate(line):
        width = len(char.encode("utf-8"))
        if size + width > 75:
            chunks.append(line[start:end])
            start = end
            size = 1
        size += width
    chunks.append(line[start:])
    return "\r\n ".join(chunks)


def render_calendar(bookings, *, generated_at):
    stamp = _utc_stamp(generated_at)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Studio Booking//Calendar//EN",
        f"METHOD:{CALENDAR_METHOD}",
    ]
    for booking in bookings:
        c = booking.studio_class
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:booking-{booking.pk}@studio.local",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{_utc_stamp(c.starts_at)}",
                f"DTEND:{_utc_stamp(c.ends_at)}",
                f"SUMMARY:{_escape_text(c.title)}",
                "LOCATION:Studio",
                "END:VEVENT",
            ]
        )
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold_line(line) for line in lines) + "\r\n"


def booking_attachments(booking):
    calendar = render_calendar([booking], generated_at=booking.created_at)
    attachment = MIMEText(calendar, "calendar", "utf-8")
    attachment.set_param("method", CALENDAR_METHOD)
    attachment.add_header("Content-Disposition", "attachment", filename="booking.ics")
    return [(attachment,)]


@never_cache
@api_view(["POST"])
@permission_classes([IsMember])
def rotate_calendar_token(request):
    raw = new_raw_token()
    CalendarToken.objects.update_or_create(
        user=request.user, defaults={"key_hash": hash_token(raw)}
    )
    path = reverse("calendar_feed", kwargs={"token": raw})
    return Response({"url": f"{settings.APP_BASE_URL}{path}"})


@never_cache
@require_safe
def calendar_feed(request, token):
    user_id = (
        CalendarToken.objects.filter(
            key_hash=hash_token(token), user__role=Role.MEMBER, user__is_active=True
        )
        .values_list("user_id", flat=True)
        .first()
    )
    if user_id is None:
        raise Http404
    bookings = (
        Booking.objects.filter(
            user_id=user_id,
            status__in=RESERVED_BOOKING_STATUSES,
            studio_class__status=StudioClass.Status.SCHEDULED,
        )
        .select_related("studio_class")
        .order_by("studio_class__starts_at", "id")
    )
    return HttpResponse(
        render_calendar(bookings, generated_at=clock.now()),
        content_type=f"{CALENDAR_MIME_TYPE}; charset=utf-8; method={CALENDAR_METHOD}",
    )
