from rest_framework import serializers

from accounts.models import Role, User
from bookings.models import RESERVED_BOOKING_STATUSES
from core import clock


class ClassInputSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=200)
    description = serializers.CharField(allow_blank=True, required=False, default="")
    instructorId = serializers.IntegerField()
    startsAt = serializers.DateTimeField()
    durationMinutes = serializers.IntegerField(min_value=15, max_value=240)
    capacity = serializers.IntegerField(min_value=1, max_value=100)
    creditCost = serializers.IntegerField(min_value=1, max_value=1000)

    def validate_instructorId(self, value):
        if not User.objects.filter(pk=value, role=Role.INSTRUCTOR, is_active=True).exists():
            raise serializers.ValidationError("Không tìm thấy giảng viên.")
        return value


FIELD_MAP = {
    "title": "title",
    "description": "description",
    "instructorId": "instructor_id",
    "startsAt": "starts_at",
    "durationMinutes": "duration_minutes",
    "capacity": "capacity",
    "creditCost": "credit_cost",
}


def class_json(c) -> dict:
    booked = getattr(c, "booked_count", None)
    if booked is None:
        booked = c.bookings.filter(status__in=RESERVED_BOOKING_STATUSES).count()
    offered = getattr(c, "offered_count", None)
    if offered is None:
        offered = c.waitlist_entries.filter(
            status="waiting", offer_expires_at__isnull=False
        ).count()
    cancelled = c.status == "cancelled"
    return {
        "id": c.id,
        "title": c.title,
        "description": c.description,
        "instructorId": c.instructor_id,
        "instructor": {"id": c.instructor_id, "fullName": c.instructor.full_name},
        "startsAt": clock.iso(c.starts_at),
        "endsAt": clock.iso(c.ends_at),
        "durationMinutes": c.duration_minutes,
        "capacity": c.capacity,
        "creditCost": c.credit_cost,
        "bookedCount": booked,
        "spotsLeft": 0 if cancelled else max(c.capacity - booked - offered, 0),
        "status": c.status,
    }
