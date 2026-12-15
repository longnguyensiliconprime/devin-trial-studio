import json
from datetime import datetime

from django.conf import settings
from django.core.management import call_command
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from core import clock
from core.errors import json_error
from core.jobs import run_due_jobs


def test_hook(view):
    @csrf_exempt
    def wrapper(request, *args, **kwargs):
        if not settings.TEST_HOOKS:
            return json_error(404, "NOT_FOUND", "Không tìm thấy.")
        if request.method != "POST":
            return json_error(405, "METHOD_NOT_ALLOWED", "Chỉ hỗ trợ POST.")
        return view(request, *args, **kwargs)

    return wrapper


@test_hook
def reset(request):
    from accounts.models import User
    from accounts.seed import ensure_admin

    call_command("flush", interactive=False, verbosity=0)
    with transaction.atomic():
        ensure_admin(User)
    return JsonResponse({"status": "ok"})


@test_hook
def set_clock(request):
    try:
        payload = json.loads(request.body or b"{}")
    except ValueError:
        return json_error(400, "INVALID_JSON", "Dữ liệu JSON không hợp lệ.")
    if not isinstance(payload, dict) or "now" not in payload:
        return json_error(422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ.", {"now": "required"})
    value = payload["now"]
    if value is None:
        clock.set_override(None)
        return JsonResponse({"now": None})
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        parsed = None
    if parsed is None or parsed.tzinfo is None:
        return json_error(
            422, "VALIDATION_ERROR", "Dữ liệu không hợp lệ.", {"now": "ISO-8601 with offset"}
        )
    clock.set_override(parsed)
    return JsonResponse({"now": parsed.isoformat()})


@test_hook
def run_jobs(request):
    return JsonResponse({"ran": run_due_jobs()})
