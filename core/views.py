from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render

from core.errors import json_error

JSON_PREFIXES = ("/api/", "/__test/", "/healthz")


def healthz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return json_error(503, "UNAVAILABLE", "Cơ sở dữ liệu chưa sẵn sàng.")
    return JsonResponse({"status": "ok"})


def _wants_json(request):
    return request.path.startswith(JSON_PREFIXES)


def handler404(request, exception=None):
    if _wants_json(request):
        return json_error(404, "NOT_FOUND", "Không tìm thấy.")
    return render(request, "errors/404.html", status=404)


def handler500(request):
    if _wants_json(request):
        return json_error(500, "INTERNAL_ERROR", "Lỗi máy chủ.")
    return render(request, "errors/500.html", status=500)
