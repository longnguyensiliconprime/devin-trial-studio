from rest_framework import serializers
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from bookings import services, waitlist
from core import clock
from core.errors import ApiError
from core.permissions import IsAdmin, IsInstructorOrAdmin, IsMember
from studio.serializers import class_json


def booking_json(b) -> dict:
    return {
        "id": b.id,
        "status": b.status,
        "creditsPaid": b.credits_paid,
        "refundedCredits": b.refunded_credits,
        "createdAt": clock.iso(b.created_at),
        "cancelledAt": clock.iso(b.cancelled_at),
        "cancelReason": b.cancel_reason or None,
        "attendanceMarkedAt": clock.iso(b.attendance_marked_at),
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
    booking = services.cancel_booking(request.user, booking_id)
    data = booking_json(booking)
    if booking.refund_reason:
        data["refundReason"] = booking.refund_reason
    return Response(data)


@api_view(["GET"])
@permission_classes([IsMember])
def my_bookings(request):
    return Response([booking_json(b) for b in services.member_bookings(request.user)])


def entry_json(e) -> dict:
    return {
        "entryId": e.id,
        "position": e.position if e.status == "waiting" else None,
        "status": e.status,
        "classId": e.studio_class_id,
        "joinedAt": clock.iso(e.created_at),
        "offeredAt": clock.iso(e.offered_at),
        "offerExpiresAt": clock.iso(e.offer_expires_at),
        "class": class_json(e.studio_class),
    }


def line_json(e) -> dict:
    return {
        "entryId": e.id,
        "position": e.position,
        "memberId": e.user_id,
        "fullName": e.user.full_name,
        "email": e.user.email,
        "joinedAt": clock.iso(e.created_at),
    }


@api_view(["POST"])
@permission_classes([IsMember])
def join_waitlist(request, class_id):
    return Response(entry_json(waitlist.join(request.user, class_id)), status=201)


@api_view(["DELETE"])
@permission_classes([IsMember])
def leave_waitlist(request, entry_id):
    return Response(entry_json(waitlist.leave(request.user, entry_id)))


@api_view(["GET"])
@permission_classes([IsMember])
def my_waitlist(request):
    return Response([entry_json(e) for e in waitlist.member_entries(request.user)])


@api_view(["POST"])
@permission_classes([IsMember])
def accept_waitlist_offer(request, entry_id):
    return Response(booking_json(waitlist.accept(request.user, entry_id)))


@api_view(["GET"])
@permission_classes([IsAdmin])
def admin_class_waitlist(request, class_id):
    from studio.models import StudioClass

    if not StudioClass.objects.filter(pk=class_id).exists():
        raise ApiError(404, "NOT_FOUND", "Không tìm thấy lớp.")
    return Response([line_json(e) for e in waitlist.class_line(class_id)])


class AttendanceInputSerializer(serializers.Serializer):
    bookingId = serializers.IntegerField()
    status = serializers.ChoiceField(choices=["attended", "no_show"])


@api_view(["PUT"])
@permission_classes([IsInstructorOrAdmin])
def mark_attendance(request, class_id):
    serializer = AttendanceInputSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    booking = services.mark_attendance(request.user, class_id, data["bookingId"], data["status"])
    return Response(booking_json(booking))


@api_view(["DELETE"])
@permission_classes([IsAdmin])
def lift_suspension(request, member_id):
    return Response(services.lift_suspension(member_id))
