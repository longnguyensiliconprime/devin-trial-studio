from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts import services
from accounts.models import Role, User
from accounts.serializers import (
    InstructorCreateSerializer,
    LoginSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetSerializer,
    RegisterSerializer,
    user_json,
)
from core.permissions import IsAdmin


def validated(serializer_class, request) -> dict:
    serializer = serializer_class(data=request.data)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


@api_view(["POST"])
def register(request):
    data = validated(RegisterSerializer, request)
    user = services.register_member(data["email"], data["password"], data["fullName"])
    return Response(user_json(user), status=201)


@api_view(["POST"])
def login(request):
    data = validated(LoginSerializer, request)
    user = services.authenticate(data["email"], data["password"])
    return Response({"token": services.issue_token(user), "user": user_json(user)})


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def logout(request):
    services.revoke_token(request.auth)
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(user_json(request.user))


@api_view(["POST"])
def password_reset(request):
    data = validated(PasswordResetSerializer, request)
    services.request_password_reset(data["email"])
    return Response({"status": "accepted"}, status=202)


@api_view(["POST"])
def password_reset_confirm(request):
    data = validated(PasswordResetConfirmSerializer, request)
    services.confirm_password_reset(data["token"], data["newPassword"])
    return Response({"status": "ok"})


@api_view(["GET", "POST"])
@permission_classes([IsAdmin])
def admin_instructors(request):
    if request.method == "POST":
        data = validated(InstructorCreateSerializer, request)
        user = services.create_instructor(data["email"], data["fullName"])
        return Response(user_json(user), status=201)
    instructors = User.objects.filter(role=Role.INSTRUCTOR).order_by("full_name", "id")
    return Response([user_json(u) for u in instructors])
