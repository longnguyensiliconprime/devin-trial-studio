from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.views import validated
from bookings import services as booking_services
from bookings import waitlist
from bookings.models import RESERVED_BOOKING_STATUSES, Booking
from bookings.views import line_json
from core import clock
from core.errors import ApiError
from core.permissions import IsAdmin, IsInstructor
from studio import series, services
from studio.models import StudioClass
from studio.serializers import ClassInputSerializer, class_json


def _get_class(class_id, **filters) -> StudioClass:
    c = services.with_counts().filter(pk=class_id, **filters).first()
    if c is None:
        raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
    return c


@api_view(["GET"])
def public_classes(request):
    start, end = services.parse_range(
        request.query_params.get("from"), request.query_params.get("to")
    )
    return Response([class_json(c) for c in services.classes_between(start, end)])


@api_view(["GET"])
def public_class_detail(request, class_id):
    return Response(class_json(_get_class(class_id)))


@api_view(["GET", "POST"])
@permission_classes([IsAdmin])
def admin_classes(request):
    if request.method == "POST":
        c = services.create_class(validated(ClassInputSerializer, request))
        return Response(class_json(_get_class(c.id)), status=201)
    qs = services.with_counts().order_by("starts_at", "id")
    if request.query_params.get("from") or request.query_params.get("to"):
        start, end = services.parse_range(
            request.query_params.get("from"), request.query_params.get("to")
        )
        qs = services.classes_between(start, end)
    return Response([class_json(c) for c in qs])


@api_view(["GET", "PATCH", "DELETE"])
@permission_classes([IsAdmin])
def admin_class_detail(request, class_id):
    if request.method == "PATCH":
        serializer = ClassInputSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        scope = request.query_params.get("scope", "one")
        if scope == "one":
            services.update_class(class_id, serializer.validated_data)
        elif scope == "future":
            series.update_future(class_id, serializer.validated_data)
        else:
            raise ApiError(
                422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ.", {"scope": "one|future"}
            )
    elif request.method == "DELETE":
        services.delete_class(class_id)
        return Response({"status": "deleted"})
    return Response(class_json(_get_class(class_id)))


@api_view(["POST"])
@permission_classes([IsAdmin])
def admin_series(request):
    template, classes = series.create_series(validated(series.SeriesInputSerializer, request))
    return Response({"id": template.id, "classIds": [c.id for c in classes]}, status=201)


@api_view(["POST"])
@permission_classes([IsAdmin])
def admin_cancel_class(request, class_id):
    booking_services.cancel_class(class_id)
    return Response(class_json(_get_class(class_id)))


@api_view(["GET"])
@permission_classes([IsInstructor])
def instructor_classes(request):
    return Response([class_json(c) for c in services.instructor_upcoming(request.user)])


@api_view(["GET"])
@permission_classes([IsInstructor])
def instructor_roster(request, class_id):
    c = _get_class(class_id, instructor=request.user)
    bookings = (
        Booking.objects.filter(studio_class=c, status__in=RESERVED_BOOKING_STATUSES)
        .select_related("user")
        .order_by("created_at", "id")
    )
    return Response(
        {
            "class": class_json(c),
            "roster": [
                {
                    "bookingId": b.id,
                    "memberId": b.user_id,
                    "fullName": b.user.full_name,
                    "email": b.user.email,
                    "bookedAt": clock.iso(b.created_at),
                    "status": b.status,
                    "attendanceMarkedAt": clock.iso(b.attendance_marked_at),
                }
                for b in bookings
            ],
            "waitlist": [line_json(e) for e in waitlist.class_line(c)],
        }
    )
