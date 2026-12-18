"""Member, admin and instructor pages. They call the same services as the JSON API."""

from datetime import date, timedelta
from functools import wraps

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.http import require_POST

from accounts import services as accounts
from accounts.models import Role, User
from accounts.serializers import InstructorCreateSerializer
from billing import services as billing
from billing.models import CreditAccount, CreditPack, LedgerEntry
from billing.views import PackSerializer
from bookings import services as bookings
from bookings import waitlist
from bookings.models import RESERVED_BOOKING_STATUSES, Booking
from core import clock
from core.errors import ApiError
from studio import services as studio
from studio.models import StudioClass
from studio.serializers import ClassInputSerializer

FIELD_LABELS = {
    "title": "Tên lớp",
    "description": "Mô tả",
    "instructorId": "Giảng viên",
    "startsAt": "Thời gian bắt đầu",
    "durationMinutes": "Thời lượng",
    "capacity": "Sức chứa",
    "creditCost": "Số buổi",
    "name": "Tên gói",
    "credits": "Số buổi",
    "priceVnd": "Giá",
    "email": "Email",
    "fullName": "Họ tên",
}

LEDGER_LABELS = {
    LedgerEntry.Reason.PURCHASE: "Mua gói",
    LedgerEntry.Reason.BOOKING: "Đặt lớp",
    LedgerEntry.Reason.BOOKING_REFUND: "Hoàn buổi (hủy đặt)",
    LedgerEntry.Reason.CLASS_CANCELLED_REFUND: "Hoàn buổi (lớp bị hủy)",
}


def role_required(role):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                # A POST action cannot be replayed after login; return to the page it came from.
                target = (
                    request.get_full_path() if request.method == "GET" else posted_next(request)
                )
                return redirect(f"/login?{urlencode({'next': target})}" if target else "/login")
            if request.user.role != role:
                messages.error(request, "Bạn không có quyền truy cập trang này.")
                return redirect(home_for(request.user))
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def home_for(user) -> str:
    return {Role.ADMIN: "/admin", Role.INSTRUCTOR: "/instructor"}.get(user.role, "/classes")


def posted_next(request) -> str:
    target = request.POST.get("next", "")
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        return target
    return ""


def back(request, default: str):
    return redirect(posted_next(request) or default)


def errors_text(errors) -> str:
    parts = []
    for field, value in errors.items():
        msg = value[0] if isinstance(value, list) else value
        label = FIELD_LABELS.get(field)
        parts.append(f"{label}: {msg}" if label else str(msg))
    return " ".join(parts)


def vnd(amount: int) -> str:
    return f"{amount:,}".replace(",", ".") + " ₫"


def class_view(c, booked_ids=frozenset(), waitlist_positions=None) -> dict:
    now = clock.now()
    cancelled = c.status == StudioClass.Status.CANCELLED
    offered = getattr(c, "offered_count", 0) or 0
    spots = 0 if cancelled else max(c.capacity - c.booked_count - offered, 0)
    return {
        "obj": c,
        "when": clock.format_vi(c.starts_at),
        "spots_left": spots,
        "cancelled": cancelled,
        "started": c.starts_at <= now,
        "booked_by_me": c.id in booked_ids,
        "waitlist_position": (waitlist_positions or {}).get(c.id),
    }


# ---- member ----


WEEK_MARGIN = timedelta(days=14)


def classes_page(request):
    today = clock.today()
    try:
        start = (
            date.fromisoformat(request.GET.get("start", "")) if request.GET.get("start") else today
        )
    except ValueError:
        start = today
    if not date.min + WEEK_MARGIN <= start <= date.max - WEEK_MARGIN:
        start = today
    end = start + timedelta(days=6)
    booked_ids = set()
    waitlist_positions = {}
    if request.user.is_authenticated and request.user.role == Role.MEMBER:
        booked_ids = set(
            Booking.objects.filter(
                user=request.user, status__in=RESERVED_BOOKING_STATUSES
            ).values_list(
                "studio_class_id", flat=True
            )
        )
        waitlist_positions = {
            e.studio_class_id: e.position for e in waitlist.member_entries(request.user)
        }
    days = []
    for c in studio.classes_between(start, end):
        day = clock.to_studio(c.starts_at).date()
        if not days or days[-1]["date"] != day:
            days.append({"date": day, "label": clock.WEEKDAYS_VI[day.weekday()], "classes": []})
        days[-1]["classes"].append(class_view(c, booked_ids, waitlist_positions))
    ctx = {
        "days": days,
        "start": start,
        "end": end,
        "prev": (start - timedelta(days=7)).isoformat(),
        "next": (start + timedelta(days=7)).isoformat(),
        "self_url": f"/classes?start={start.isoformat()}",
        "is_member": request.user.is_authenticated and request.user.role == Role.MEMBER,
    }
    return render(request, "web/classes.html", ctx)


@require_POST
@role_required(Role.MEMBER)
def book_class(request, class_id):
    try:
        booking = bookings.book(request.user, class_id)
    except ApiError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f"Đã đặt lớp {booking.studio_class.title}.")
    return back(request, "/classes")


@require_POST
@role_required(Role.MEMBER)
def join_class_waitlist(request, class_id):
    try:
        entry = waitlist.join(request.user, class_id)
    except ApiError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(
            request,
            f"Đã vào danh sách chờ lớp {entry.studio_class.title} (vị trí {entry.position}).",
        )
    return back(request, "/classes")


@require_POST
@role_required(Role.MEMBER)
def leave_class_waitlist(request, entry_id):
    try:
        entry = waitlist.leave(request.user, entry_id)
    except ApiError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f"Đã rời danh sách chờ lớp {entry.studio_class.title}.")
    return redirect("/me")


@require_POST
@role_required(Role.MEMBER)
def accept_waitlist_offer(request, entry_id):
    try:
        booking = waitlist.accept(request.user, entry_id)
    except ApiError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f"Đã xác nhận chỗ trong lớp {booking.studio_class.title}.")
    return redirect("/me")


@role_required(Role.MEMBER)
def me_page(request):
    account = CreditAccount.objects.filter(user=request.user).first()
    now = clock.now()
    my_bookings = [
        {
            "obj": b,
            "when": clock.format_vi(b.studio_class.starts_at),
            "can_cancel": b.status == Booking.Status.BOOKED and b.studio_class.starts_at > now,
        }
        for b in bookings.member_bookings(request.user)
    ]
    ledger = [
        {"obj": e, "when": clock.format_vi(e.at), "label": LEDGER_LABELS.get(e.reason, e.reason)}
        for e in LedgerEntry.objects.filter(user=request.user).order_by("-at", "-id")[:50]
    ]
    packs = [
        {"obj": p, "price": vnd(p.price_vnd)}
        for p in CreditPack.objects.filter(is_active=True).order_by("price_vnd", "id")
    ]
    waiting = [
        {
            "obj": e,
            "when": clock.format_vi(e.studio_class.starts_at),
            "position": e.position,
            "offer_active": bool(e.offer_expires_at and e.offer_expires_at > now),
        }
        for e in waitlist.member_entries(request.user)
    ]
    ctx = {
        "balance": account.balance if account else 0,
        "packs": packs,
        "bookings": my_bookings,
        "waitlist": waiting,
        "ledger": ledger,
    }
    return render(request, "web/me.html", ctx)


@require_POST
@role_required(Role.MEMBER)
def buy_pack(request, pack_id):
    try:
        checkout = billing.start_checkout(request.user, pack_id)
    except ApiError as exc:
        messages.error(request, exc.message)
        return redirect("/me")
    return redirect(f"/fakepay/{checkout.id}")


def cancel_confirmation_context(booking, now):
    return {
        "booking": booking,
        "when": clock.format_vi(booking.studio_class.starts_at),
        "refund": bookings.booking_cancellation_refund(booking, booking.studio_class, now)[0],
    }


def cancel_confirmation_booking(user, booking_id):
    return (
        Booking.objects.filter(pk=booking_id, user=user)
        .select_related("studio_class", "studio_class__instructor")
        .first()
    )


@role_required(Role.MEMBER)
def confirm_cancel_my_booking(request, booking_id):
    booking = cancel_confirmation_booking(request.user, booking_id)
    now = clock.now()
    if (
        booking is None
        or booking.status != Booking.Status.BOOKED
        or booking.studio_class.starts_at <= now
    ):
        messages.error(request, "Không thể hủy lượt đặt này.")
        return redirect("/me")
    return render(request, "web/cancel_booking.html", cancel_confirmation_context(booking, now))


@require_POST
@role_required(Role.MEMBER)
def cancel_my_booking(request, booking_id):
    raw_expected = request.POST.get("expectedRefund")
    try:
        expected_refund = int(raw_expected) if raw_expected is not None else None
    except ValueError:
        expected_refund = None
    try:
        booking = bookings.cancel_booking(
            request.user, booking_id, expected_refund=expected_refund
        )
    except ApiError as exc:
        messages.error(request, exc.message)
        if exc.code == "REFUND_CHANGED":
            booking = cancel_confirmation_booking(request.user, booking_id)
            now = clock.now()
            if booking is not None and booking.status == Booking.Status.BOOKED:
                return render(
                    request,
                    "web/cancel_booking.html",
                    cancel_confirmation_context(booking, now),
                )
    else:
        notice = booking.studio_class.starts_at - booking.cancelled_at
        if booking.refunded_credits or notice >= bookings.PARTIAL_REFUND_NOTICE:
            detail = f"Hoàn {booking.refunded_credits}/{booking.credits_paid} buổi."
        else:
            detail = "Hủy trong vòng 2 giờ nên không được hoàn buổi."
        messages.success(request, f"Đã hủy đặt lớp {booking.studio_class.title}. {detail}")
    return redirect("/me")


# ---- admin ----


def class_form_values(post) -> dict:
    return {
        "title": post.get("title", "").strip(),
        "description": post.get("description", "").strip(),
        "instructorId": post.get("instructorId", ""),
        "startsAt": post.get("startsAt", ""),
        "durationMinutes": post.get("durationMinutes", ""),
        "capacity": post.get("capacity", ""),
        "creditCost": post.get("creditCost", ""),
    }


@role_required(Role.ADMIN)
def admin_page(request):
    form = {"durationMinutes": "60", "capacity": "12", "creditCost": "1"}
    pack_form, instructor_form = {}, {}
    status = 200
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "create_class":
            form = class_form_values(request.POST)
            serializer = ClassInputSerializer(data=form)
            if serializer.is_valid():
                try:
                    c = studio.create_class(serializer.validated_data)
                except ApiError as exc:
                    messages.error(request, exc.message)
                else:
                    messages.success(request, f"Đã tạo lớp {c.title}.")
                    return redirect("/admin")
            else:
                messages.error(request, errors_text(serializer.errors))
        elif action == "create_pack":
            pack_form = {
                k: request.POST.get(k, "").strip() for k in ("name", "credits", "priceVnd")
            }
            serializer = PackSerializer(data=pack_form)
            if serializer.is_valid():
                v = serializer.validated_data
                CreditPack.objects.create(
                    name=v["name"], credits=v["credits"], price_vnd=v["priceVnd"]
                )
                messages.success(request, f"Đã tạo gói {v['name']}.")
                return redirect("/admin")
            messages.error(request, errors_text(serializer.errors))
        elif action == "invite_instructor":
            instructor_form = {k: request.POST.get(k, "").strip() for k in ("email", "fullName")}
            serializer = InstructorCreateSerializer(data=instructor_form)
            if serializer.is_valid():
                v = serializer.validated_data
                try:
                    user = accounts.create_instructor(v["email"], v["fullName"])
                except ApiError as exc:
                    messages.error(request, exc.message)
                else:
                    messages.success(request, f"Đã gửi lời mời tới {user.email}.")
                    return redirect("/admin")
            else:
                messages.error(request, errors_text(serializer.errors))
        status = 400
    now = clock.now()
    upcoming = studio.with_counts(
        StudioClass.objects.filter(starts_at__gte=now - timedelta(days=1))
    ).order_by("starts_at", "id")
    ctx = {
        "form": form,
        "pack_form": pack_form,
        "instructor_form": instructor_form,
        "instructors": User.objects.filter(role=Role.INSTRUCTOR, is_active=True).order_by(
            "full_name", "id"
        ),
        "classes": [class_view(c) for c in upcoming],
        "packs": [
            {"obj": p, "price": vnd(p.price_vnd)}
            for p in CreditPack.objects.order_by("-is_active", "price_vnd", "id")
        ],
    }
    return render(request, "web/admin.html", ctx, status=status)


@require_POST
@role_required(Role.ADMIN)
def admin_cancel_class(request, class_id):
    try:
        c = bookings.cancel_class(class_id)
    except ApiError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, f"Đã hủy lớp {c.title} và hoàn buổi cho học viên.")
    return redirect("/admin")


@require_POST
@role_required(Role.ADMIN)
def admin_delete_class(request, class_id):
    try:
        studio.delete_class(class_id)
    except ApiError as exc:
        messages.error(request, exc.message)
    else:
        messages.success(request, "Đã xóa lớp.")
    return redirect("/admin")


@require_POST
@role_required(Role.ADMIN)
def admin_toggle_pack(request, pack_id):
    pack = CreditPack.objects.filter(pk=pack_id).first()
    if pack is None:
        messages.error(request, "Không tìm thấy gói.")
    else:
        pack.is_active = not pack.is_active
        pack.save(update_fields=["is_active"])
        state = "mở bán" if pack.is_active else "ngừng bán"
        messages.success(request, f"Đã {state} gói {pack.name}.")
    return redirect("/admin")


# ---- instructor ----


@role_required(Role.INSTRUCTOR)
def instructor_page(request):
    classes = []
    for c in studio.instructor_attendance_visible(request.user):
        roster = (
            Booking.objects.filter(studio_class=c, status__in=RESERVED_BOOKING_STATUSES)
            .select_related("user")
            .order_by("user__full_name", "id")
        )
        classes.append(
            {
                **class_view(c),
                "roster": [{"obj": b, "user": b.user} for b in roster],
                "waitlist": waitlist.class_line(c),
                "attendance_open": bookings.attendance_window_open(c, clock.now()),
            }
        )
    return render(request, "web/instructor.html", {"classes": classes})


@require_POST
@role_required(Role.INSTRUCTOR)
def instructor_mark_attendance(request, class_id):
    try:
        booking_id = int(request.POST.get("bookingId", "0"))
    except ValueError:
        booking_id = 0
    try:
        booking = bookings.mark_attendance(
            request.user, class_id, booking_id, request.POST.get("status", "")
        )
    except ApiError as exc:
        messages.error(request, exc.message)
    else:
        label = "có mặt" if booking.status == Booking.Status.ATTENDED else "vắng mặt"
        messages.success(request, f"Đã điểm danh {booking.user.full_name}: {label}.")
    return redirect("/instructor")
