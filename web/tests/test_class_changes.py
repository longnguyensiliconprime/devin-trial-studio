from datetime import timedelta

import pytest

from bookings import services
from core import clock

pytestmark = pytest.mark.django_db


def test_cancel_confirmation_previews_schedule_change_refund(
    auth,
    client,
    make_class,
    make_user,
    grant_credits,
):
    user = make_user()
    client.force_login(user)
    c = make_class(starts_at=clock.now() + timedelta(hours=4), credit_cost=3)
    grant_credits(user, c.credit_cost)
    booking = services.book(user, c.id)
    assert (
        auth("admin")
        .patch(
            f"/api/admin/classes/{c.id}",
            {"startsAt": clock.iso(c.starts_at - timedelta(hours=3))},
        )
        .status_code
        == 200
    )
    response = client.get(f"/me/bookings/{booking.id}/cancel/confirm")
    assert response.status_code == 200
    assert 'name="expectedRefund" value="3"' in response.content.decode()


def test_admin_form_reports_instructor_conflict(client, make_class, make_user):
    client.force_login(make_user("admin"))
    c = make_class()
    response = client.post(
        "/admin",
        {
            "action": "create_class",
            "title": "Trùng giờ",
            "instructorId": c.instructor_id,
            "startsAt": clock.iso(c.starts_at),
            "durationMinutes": 60,
            "capacity": 10,
            "creditCost": 1,
        },
    )
    assert response.status_code == 400
    assert "Giảng viên đã có lớp trùng giờ." in response.content.decode()
