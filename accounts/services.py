from datetime import timedelta

from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import IntegrityError, transaction

from accounts.models import (
    AuthToken,
    OneTimeToken,
    Role,
    User,
    hash_token,
    new_raw_token,
    normalize_email,
)
from core import clock
from core.emails import send_email
from core.errors import ApiError

MIN_PASSWORD_LENGTH = 10
RESET_TTL = timedelta(minutes=60)
INVITE_TTL = timedelta(hours=72)
_DUMMY_HASH = make_password("timing-equalizer-password")


def email_taken() -> ApiError:
    return ApiError(409, "EMAIL_TAKEN", "Email này đã được sử dụng.")


def register_member(email: str, password: str, full_name: str) -> User:
    email = normalize_email(email)
    if User.objects.filter(email=email).exists():
        raise email_taken()
    try:
        with transaction.atomic():
            user = User.objects.create_user(
                email, password, full_name=full_name.strip(), role=Role.MEMBER
            )
    except IntegrityError as exc:
        raise email_taken() from exc
    send_email("welcome", user.email, {"user": user})
    return user


def authenticate(email: str, password: str) -> User:
    user = User.objects.filter(email=normalize_email(email)).first()
    if user is None:
        check_password(password, _DUMMY_HASH)
        raise ApiError(401, "INVALID_CREDENTIALS", "Email hoặc mật khẩu không đúng.")
    if not user.check_password(password) or not user.is_active:
        raise ApiError(401, "INVALID_CREDENTIALS", "Email hoặc mật khẩu không đúng.")
    return user


def issue_token(user: User) -> str:
    raw = new_raw_token()
    AuthToken.objects.create(user=user, key_hash=hash_token(raw))
    return raw


def revoke_token(token: AuthToken) -> None:
    AuthToken.objects.filter(pk=token.pk).delete()


def _issue_link_token(user: User, purpose: str, ttl: timedelta) -> str:
    raw = new_raw_token()
    now = clock.now()
    OneTimeToken.objects.create(
        user=user, purpose=purpose, token_hash=hash_token(raw), created_at=now, expires_at=now + ttl
    )
    return f"{settings.APP_BASE_URL}/reset-password?token={raw}"


def request_password_reset(email: str) -> None:
    user = User.objects.filter(email=normalize_email(email), is_active=True).first()
    if user is None:
        return
    link = _issue_link_token(user, OneTimeToken.Purpose.PASSWORD_RESET, RESET_TTL)
    send_email("password_reset", user.email, {"user": user, "link": link})


def confirm_password_reset(raw_token: str, new_password: str) -> User:
    invalid = ApiError(400, "INVALID_TOKEN", "Liên kết không hợp lệ hoặc đã hết hạn.")
    with transaction.atomic():
        token = (
            OneTimeToken.objects.select_for_update()
            .select_related("user")
            .filter(token_hash=hash_token(raw_token or ""))
            .first()
        )
        now = clock.now()
        if token is None or token.used_at is not None or token.expires_at <= now:
            raise invalid
        token.used_at = now
        token.save(update_fields=["used_at"])
        user = token.user
        user.set_password(new_password)
        user.save(update_fields=["password"])
        AuthToken.objects.filter(user=user).delete()
    return user


def create_instructor(email: str, full_name: str) -> User:
    email = normalize_email(email)
    if User.objects.filter(email=email).exists():
        raise email_taken()
    try:
        with transaction.atomic():
            user = User.objects.create_user(
                email, None, full_name=full_name.strip(), role=Role.INSTRUCTOR
            )
            link = _issue_link_token(user, OneTimeToken.Purpose.INVITE, INVITE_TTL)
    except IntegrityError as exc:
        raise email_taken() from exc
    send_email("instructor_invite", user.email, {"user": user, "link": link})
    return user
