from django.contrib import messages
from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts import services
from accounts.serializers import PasswordResetConfirmSerializer, RegisterSerializer
from core.errors import ApiError
from web.pages import home_for


def safe_next(request) -> str | None:
    target = request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return None


def first_error(errors) -> str:
    value = next(iter(errors.values()))
    return str(value[0] if isinstance(value, list) else value)


def home(request):
    if request.user.is_authenticated:
        return redirect(home_for(request.user))
    return render(request, "web/home.html")


def login_view(request):
    ctx = {
        "heading": "Đăng nhập",
        "show_email": True,
        "show_password": True,
        "submit_label": "Đăng nhập",
        "links": [
            ("/register", "Chưa có tài khoản? Đăng ký"),
            ("/forgot-password", "Quên mật khẩu?"),
        ],
    }
    if request.method == "POST":
        ctx["values"] = {"email": request.POST.get("email", "")}
        try:
            user = services.authenticate(
                request.POST.get("email", ""), request.POST.get("password", "")
            )
        except ApiError as exc:
            ctx["error"] = exc.message
            return render(request, "web/auth_form.html", ctx, status=400)
        django_login(request, user)
        messages.success(request, "Đăng nhập thành công.")
        return redirect(safe_next(request) or home_for(user))
    return render(request, "web/auth_form.html", ctx)


def register_view(request):
    ctx = {
        "heading": "Đăng ký",
        "show_fullname": True,
        "show_email": True,
        "show_password": True,
        "password_label": "Mật khẩu (ít nhất 10 ký tự)",
        "password_autocomplete": "new-password",
        "submit_label": "Tạo tài khoản",
        "links": [("/login", "Đã có tài khoản? Đăng nhập")],
    }
    if request.method == "POST":
        data = {k: request.POST.get(k, "") for k in ("email", "password", "fullName")}
        ctx["values"] = data
        serializer = RegisterSerializer(data=data)
        if not serializer.is_valid():
            ctx["error"] = first_error(serializer.errors)
            return render(request, "web/auth_form.html", ctx, status=400)
        v = serializer.validated_data
        try:
            user = services.register_member(v["email"], v["password"], v["fullName"])
        except ApiError as exc:
            ctx["error"] = exc.message
            return render(request, "web/auth_form.html", ctx, status=400)
        django_login(request, user)
        messages.success(request, "Đăng ký thành công. Chào mừng bạn!")
        return redirect(home_for(user))
    return render(request, "web/auth_form.html", ctx)


@require_POST
def logout_view(request):
    django_logout(request)
    return redirect("/login")


def forgot_password_view(request):
    ctx = {
        "heading": "Quên mật khẩu",
        "show_email": True,
        "submit_label": "Gửi liên kết",
        "info": "Nhập email, chúng tôi sẽ gửi liên kết đặt lại mật khẩu.",
        "links": [("/login", "Quay lại đăng nhập")],
    }
    if request.method == "POST":
        services.request_password_reset(request.POST.get("email", ""))
        messages.success(request, "Nếu email tồn tại, liên kết đã được gửi.")
        return redirect("/login")
    return render(request, "web/auth_form.html", ctx)


def reset_password_view(request):
    token = request.POST.get("token") or request.GET.get("token", "")
    ctx = {
        "heading": "Đặt mật khẩu mới",
        "show_password": True,
        "password_label": "Mật khẩu mới (ít nhất 10 ký tự)",
        "password_autocomplete": "new-password",
        "submit_label": "Lưu mật khẩu",
        "token": token,
        "links": [],
    }
    if request.method == "POST":
        data = {"token": token, "newPassword": request.POST.get("password", "")}
        serializer = PasswordResetConfirmSerializer(data=data)
        if not serializer.is_valid():
            ctx["error"] = first_error(serializer.errors)
            return render(request, "web/auth_form.html", ctx, status=400)
        try:
            services.confirm_password_reset(token, data["newPassword"])
        except ApiError as exc:
            ctx["error"] = exc.message
            return render(request, "web/auth_form.html", ctx, status=400)
        messages.success(request, "Đã đặt mật khẩu. Hãy đăng nhập.")
        return redirect("/login")
    return render(request, "web/auth_form.html", ctx)
