import logging

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.http import Http404, JsonResponse
from rest_framework import exceptions
from rest_framework.response import Response

logger = logging.getLogger(__name__)


class ApiError(exceptions.APIException):
    """A business error with a stable UPPER_SNAKE_CASE code."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        fields: dict | None = None,
        extra: dict | None = None,
    ):
        super().__init__(message)
        self.status_code = status
        self.code = code
        self.message = message
        self.fields = fields
        self.extra = extra


def error_body(
    code: str, message: str, fields: dict | None = None, extra: dict | None = None
) -> dict:
    error = {"code": code, "message": message}
    if extra:
        error.update(extra)
    if fields is not None:
        error["fields"] = fields
    return {"error": error}


def json_error(status: int, code: str, message: str, fields: dict | None = None) -> JsonResponse:
    return JsonResponse(
        error_body(code, message, fields), status=status, json_dumps_params={"ensure_ascii": False}
    )


def _first_message(detail) -> str:
    if isinstance(detail, list):
        return _first_message(detail[0]) if detail else ""
    if isinstance(detail, dict):
        return _first_message(next(iter(detail.values()), ""))
    return str(detail)


def _flatten_fields(detail, prefix: str = "") -> dict:
    if not isinstance(detail, dict):
        return {prefix or "non_field_errors": _first_message(detail)}
    fields = {}
    for key, value in detail.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            fields.update(_flatten_fields(value, name))
        else:
            fields[name] = _first_message(value)
    return fields


_SIMPLE = [
    (exceptions.NotAuthenticated, 401, "UNAUTHENTICATED", "Cần đăng nhập."),
    (exceptions.AuthenticationFailed, 401, "UNAUTHENTICATED", "Token không hợp lệ."),
    (exceptions.PermissionDenied, 403, "FORBIDDEN", "Bạn không có quyền thực hiện thao tác này."),
    (exceptions.NotFound, 404, "NOT_FOUND", "Không tìm thấy."),
    (exceptions.MethodNotAllowed, 405, "METHOD_NOT_ALLOWED", "Phương thức không được hỗ trợ."),
    (exceptions.NotAcceptable, 406, "NOT_ACCEPTABLE", "Không chấp nhận định dạng."),
    (exceptions.UnsupportedMediaType, 415, "UNSUPPORTED_MEDIA_TYPE", "Chỉ hỗ trợ JSON."),
    (exceptions.ParseError, 400, "INVALID_JSON", "Dữ liệu JSON không hợp lệ."),
    (exceptions.Throttled, 429, "RATE_LIMITED", "Quá nhiều yêu cầu."),
]


def exception_handler(exc, context):
    if isinstance(exc, Http404):
        exc = exceptions.NotFound()
    elif isinstance(exc, DjangoPermissionDenied):
        exc = exceptions.PermissionDenied()

    headers = {}
    if isinstance(exc, exceptions.APIException):
        if getattr(exc, "auth_header", None):
            headers["WWW-Authenticate"] = exc.auth_header
        if getattr(exc, "wait", None):
            headers["Retry-After"] = str(int(exc.wait))

    if isinstance(exc, ApiError):
        body = error_body(exc.code, exc.message, exc.fields, exc.extra)
        return Response(body, status=exc.status_code, headers=headers)
    if isinstance(exc, exceptions.ValidationError):
        fields = _flatten_fields(exc.detail)
        body = error_body("VALIDATION_ERROR", "Dữ liệu không hợp lệ.", fields)
        return Response(body, status=422, headers=headers)
    for cls, status, code, message in _SIMPLE:
        if isinstance(exc, cls):
            return Response(error_body(code, message), status=status, headers=headers)
    if isinstance(exc, exceptions.APIException):
        code = (exc.default_code or "error").upper()
        return Response(error_body(code, str(exc.detail)), status=exc.status_code)

    logger.exception("Unhandled API error", exc_info=exc)
    return Response(error_body("INTERNAL_ERROR", "Lỗi máy chủ."), status=500)
