import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template import Context, TemplateDoesNotExist
from django.template.loader import get_template, render_to_string

logger = logging.getLogger(__name__)

SUBJECTS = {
    "welcome": "Chào mừng đến Studio",
    "password_reset": "Đặt lại mật khẩu",
    "instructor_invite": "Lời mời giảng dạy",
    "receipt": "Biên nhận thanh toán",
    "booking_confirmed": "Xác nhận đặt lớp",
    "booking_cancelled": "Đã hủy đặt lớp",
    "class_cancelled": "Lớp học đã bị hủy",
    "class_changed": "Lớp học có thay đổi",
    "reminder": "Nhắc lịch: lớp học ngày mai",
    "waitlist_promoted": "Bạn đã có chỗ trong lớp",
    "waitlist_insufficient_credits": "Không đủ credit để nhận chỗ",
    "waitlist_closed": "Lớp đã bắt đầu, bạn chưa có chỗ",
    "waitlist_offer": "Có chỗ trống — xác nhận trong 30 phút",
    "booking_suspension": "Tài khoản tạm khóa đặt lớp",
}


def send_email(
    kind: str, to: str, context: dict, raise_errors: bool = False, attachments=None
) -> bool:
    """Render emails/<kind>.txt and send it over SMTP, with an HTML alternative.

    The HTML part is emails/<kind>.html when present, otherwise the text wrapped in
    emails/layout.html.

    Returns True when sent. Failures are logged and swallowed unless raise_errors is set,
    so a mail outage never rolls back a committed business action.
    """
    ctx = {"app_base_url": settings.APP_BASE_URL, "subject": SUBJECTS[kind], **context}
    # Plain text is never HTML-decoded by mail clients, so it must not be HTML-escaped.
    text = get_template(f"emails/{kind}.txt").template.render(Context(ctx, autoescape=False))
    message = EmailMultiAlternatives(SUBJECTS[kind], text, settings.DEFAULT_FROM_EMAIL, [to])
    try:
        html = render_to_string(f"emails/{kind}.html", ctx)
    except TemplateDoesNotExist:
        # The text render is a SafeString with unescaped user data; pass a plain str so the
        # layout's urlize/linebreaks escape it.
        html = render_to_string("emails/layout.html", {**ctx, "body": str.__str__(text)})
    message.attach_alternative(html, "text/html")
    for attachment in attachments or ():
        message.attach(*attachment)
    try:
        message.send()
    except Exception:
        logger.exception("Failed to send %s email to %s", kind, to)
        if raise_errors:
            raise
        return False
    return True
