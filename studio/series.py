from datetime import UTC, date, datetime, time, timedelta

from django.db import transaction
from django.db.models import DateField, ExpressionWrapper, F
from rest_framework import serializers

from bookings import waitlist
from bookings.models import RESERVED_BOOKING_STATUSES, Booking, WaitlistEntry
from bookings.services import _lock_users, held_offer_count
from core import clock
from core.errors import ApiError
from studio.models import ClassSeries, StudioClass
from studio.serializers import FIELD_MAP, ClassInputSerializer

HORIZON_DAYS = 8 * 7
PROTECTED_FIELDS = {"starts_at", "duration_minutes", "capacity", "credit_cost"}


def _last_date(tz_now):
    return date.fromordinal(min(date.max.toordinal(), tz_now.date().toordinal() + HORIZON_DAYS - 1))


def _count_end_date(start, weekdays, count):
    offsets = sorted((weekday - start.isoweekday()) % 7 for weekday in weekdays)
    weeks, index = divmod(count - 1, len(offsets))
    ordinal = start.toordinal() + weeks * 7 + offsets[index]
    if ordinal > date.max.toordinal():
        raise serializers.ValidationError({"count": "Số buổi vượt quá phạm vi ngày hợp lệ."})
    return date.fromordinal(ordinal)


class SeriesInputSerializer(ClassInputSerializer):
    startsAt = None
    weekdays = serializers.ListField(child=serializers.IntegerField(), min_length=1, max_length=7)
    localTime = serializers.RegexField(
        r"\A(?:[01][0-9]|2[0-3]):[0-5][0-9]\Z", trim_whitespace=False
    )
    startDate = serializers.DateField()
    endDate = serializers.DateField(required=False)
    count = serializers.IntegerField(min_value=1, required=False)

    def validate_localTime(self, value):
        return time.fromisoformat(value)

    def validate_weekdays(self, value):
        if any(not 1 <= day <= 7 for day in value):
            raise serializers.ValidationError("Các ngày trong tuần phải từ 1 đến 7.")
        if len(set(value)) != len(value):
            raise serializers.ValidationError("Các ngày trong tuần không được trùng nhau.")
        return sorted(value)

    def validate(self, attrs):
        if ("endDate" in attrs) == ("count" in attrs):
            raise serializers.ValidationError({"endDate": "Chỉ cung cấp endDate hoặc count."})
        start = attrs["startDate"]
        if "count" in attrs:
            attrs["endDate"] = _count_end_date(start, attrs["weekdays"], attrs.pop("count"))
        elif attrs["endDate"] < start:
            raise serializers.ValidationError({"endDate": "Không được trước startDate."})
        return attrs


def _starts_at(slot, day_offset, local_time, tz):
    day = slot + timedelta(days=day_offset)
    return datetime.combine(day, local_time.replace(fold=0), tzinfo=tz).astimezone(UTC)


def _extend(template, now):
    if template.next_date is None:
        return []

    local_now = clock.to_studio(now)
    offset = template.day_offset
    cursor = template.next_date.toordinal()
    end = template.end_date.toordinal()
    last_day = min(end, _last_date(local_now).toordinal() - offset)
    if last_day < cursor:
        return []

    start = max(cursor, local_now.date().toordinal() - offset)
    fields = {
        field: getattr(template, field) for field in FIELD_MAP.values() if field != "starts_at"
    }
    classes = []
    for ordinal in range(start, last_day + 1):
        slot = date.fromordinal(ordinal)
        if slot.isoweekday() not in template.weekdays:
            continue
        starts_at = _starts_at(slot, offset, template.local_time, local_now.tzinfo)
        if starts_at >= now:
            classes.append(
                StudioClass(series=template, series_date=slot, starts_at=starts_at, **fields)
            )
    StudioClass.objects.bulk_create(classes)
    template.next_date = date.fromordinal(last_day + 1) if last_day < end else None
    template.save(update_fields=["next_date"])
    return classes


@transaction.atomic
def create_series(data):
    template = ClassSeries.objects.create(
        **{FIELD_MAP[key]: value for key, value in data.items() if key in FIELD_MAP},
        weekdays=data["weekdays"],
        local_time=data["localTime"],
        start_date=data["startDate"],
        end_date=data["endDate"],
        next_date=data["startDate"],
    )
    return template, _extend(template, clock.now())


def extend_horizon():
    now = clock.now()
    last_day = _last_date(clock.to_studio(now))
    due = ClassSeries.objects.alias(
        effective_next=ExpressionWrapper(F("next_date") + F("day_offset"), output_field=DateField())
    ).filter(effective_next__lte=last_day)
    processed = 0
    for series_id in list(due.values_list("pk", flat=True)):
        with transaction.atomic():
            template = ClassSeries.objects.select_for_update().get(pk=series_id)
            processed += len(_extend(template, now))
    return processed


@transaction.atomic
def update_future(class_id, data):
    anchor = StudioClass.objects.filter(pk=class_id).values("series_id", "series_date").first()
    if anchor is None:
        raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")

    template = None
    targets = StudioClass.objects.filter(pk=class_id)
    if anchor["series_id"] is not None:
        template = ClassSeries.objects.select_for_update().get(pk=anchor["series_id"])
        targets = StudioClass.objects.filter(
            series=template, series_date__gte=anchor["series_date"]
        )
    targets = list(targets.select_for_update().order_by("pk"))
    selected = next((cls for cls in targets if cls.pk == class_id), None)
    if selected is None:
        raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
    if selected.status == StudioClass.Status.CANCELLED:
        raise ApiError(409, "CLASS_CANCELLED", "Lớp đã bị hủy.")

    updates = {FIELD_MAP[key]: value for key, value in data.items() if key != "startsAt"}
    template_updates = dict(updates)
    starts_at = data["startsAt"].astimezone(UTC) if "startsAt" in data else None
    local_start = None
    if template is not None and starts_at is not None:
        local_start = clock.to_studio(starts_at)
        day_offset = (local_start.date() - selected.series_date).days
        if template.end_date.toordinal() + day_offset > date.max.toordinal():
            raise serializers.ValidationError({"startsAt": "Ngày giờ vượt quá phạm vi hợp lệ."})
        template_updates.update(day_offset=day_offset, local_time=local_start.time())

    changes = []
    for cls in targets:
        if cls.status == StudioClass.Status.CANCELLED:
            continue
        values = dict(updates)
        if starts_at is not None:
            values["starts_at"] = (
                _starts_at(cls.series_date, day_offset, local_start.time(), local_start.tzinfo)
                if local_start is not None and cls.pk != class_id
                else starts_at
            )
        changed = {key: value for key, value in values.items() if getattr(cls, key) != value}
        if changed:
            changes.append((cls, changed))

    protected_ids = [cls.pk for cls, fields in changes if PROTECTED_FIELDS.intersection(fields)]
    conflicts = sorted(
        set(
            Booking.objects.filter(
                studio_class_id__in=protected_ids, status__in=RESERVED_BOOKING_STATUSES
            ).values_list("studio_class_id", flat=True)
        )
    )
    if conflicts:
        raise ApiError(
            409,
            "SERIES_EDIT_CONFLICT",
            "Một số lớp trong chuỗi đã có lượt đặt.",
            extra={"conflictingClassIds": conflicts},
        )

    increased = []
    for cls, fields in changes:
        if "capacity" in fields:
            held = held_offer_count(cls)
            if fields["capacity"] < held:
                raise ApiError(
                    422,
                    "VALIDATION_ERROR",
                    "Dữ liệu không hợp lệ.",
                    {"capacity": f"Đã có {held} người đang giữ chỗ."},
                )
            if fields["capacity"] > cls.capacity:
                increased.append(cls)
        for key, value in fields.items():
            setattr(cls, key, value)
        cls.save(update_fields=fields)

    if template is not None and template_updates:
        for field, value in template_updates.items():
            setattr(template, field, value)
        template.save(update_fields=template_updates)
        if starts_at is not None:
            _extend(template, clock.now())

    if increased:
        _lock_users(
            WaitlistEntry.objects.filter(
                studio_class__in=increased, status=WaitlistEntry.Status.WAITING
            ).values_list("user_id", flat=True)
        )
        emails = []
        now = clock.now()
        for cls in increased:
            emails.extend(waitlist.promote(cls, now))
        transaction.on_commit(lambda: waitlist.send_all(emails))
