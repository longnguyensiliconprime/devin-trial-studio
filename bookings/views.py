from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from bookings import services
from core import clock
from core.permissions import IsMember
from studio.serializers import class_json


def booking_json(b) -> dict:
    return {
        "id": b.id,
        "status": b.status,
        "creditsPaid": b.credits_paid,
        "createdAt": clock.iso(b.created_at),
        "cancelledAt": clock.iso(b.cancelled_at),
        "cancelReason": b.cancel_reason or None,
        "classId": b.studio_class_id,
        "class": class_json(b.studio_class),
    }


@api_view(["POST"])
@permission_classes([IsMember])
def book(request, class_id):
    return Response(booking_json(services.book(request.user, class_id)), status=201)


@api_view(["DELETE"])
@permission_classes([IsMember])
def cancel(request, booking_id):
    return Response(booking_json(services.cancel_booking(request.user, booking_id)))


@api_view(["GET"])
@permission_classes([IsMember])
def my_bookings(request):
    return Response([booking_json(b) for b in services.member_bookings(request.user)])
