"""FakePay: a stand-in for an external payment provider, served inside this app.

It only talks to the app through the signed webhook, exactly like a real provider would.
"""

import json
import logging
import urllib.error
import urllib.request
import uuid

from django.conf import settings
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render

from billing.models import Checkout
from billing.services import sign

logger = logging.getLogger(__name__)

RETURN_URL = "/me"


def post_webhook(body: bytes, signature: str) -> int:
    request = urllib.request.Request(
        settings.FAKEPAY_WEBHOOK_URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "X-FakePay-Signature": signature},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def send_event(checkout: Checkout, succeeded: bool) -> int:
    payload = {
        "eventId": f"evt_{uuid.uuid4().hex}",
        "type": "checkout.succeeded" if succeeded else "checkout.failed",
        "checkoutId": str(checkout.id),
        "amountVnd": checkout.amount_vnd,
    }
    body = json.dumps(payload).encode()
    return post_webhook(body, sign(body))


def pay_page(request, checkout_id):
    checkout = get_object_or_404(Checkout.objects.select_related("pack"), pk=checkout_id)
    if request.method == "POST":
        succeeded = request.POST.get("result") == "success"
        was_pending = checkout.status == Checkout.Status.PENDING
        try:
            status = send_event(checkout, succeeded)
        except OSError:
            logger.exception("FakePay could not deliver webhook for %s", checkout.id)
            status = None
        checkout.refresh_from_db()
        if status != 200:
            messages.error(request, "FakePay: không gửi được thông báo thanh toán.")
        elif not was_pending:
            messages.error(request, "Giao dịch này đã được xử lý trước đó.")
        elif succeeded and checkout.status == Checkout.Status.PAID:
            messages.success(
                request, f"Thanh toán thành công. Đã cộng {checkout.credits} buổi vào tài khoản."
            )
        elif succeeded:
            messages.error(request, "Thanh toán không được ghi nhận (phiên đã hết hạn hoặc lỗi).")
        else:
            messages.error(request, "Thanh toán thất bại.")
        return redirect(RETURN_URL)
    return render(request, "billing/fakepay.html", {"checkout": checkout})
