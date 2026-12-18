from datetime import UTC, date, datetime, timedelta

import pytest

from bookings import services as bookings
from bookings.models import Booking
from core import clock
from core.jobs import run_due_jobs
from studio.models import ClassSeries, StudioClass
from studio.series import extend_horizon

pytestmark = pytest.mark.django_db

SERIES_URL = "/api/admin/series"
NOW = datetime(2026, 1, 4, 17, 30, tzinfo=UTC)


@pytest.fixture
def series_payload(make_user, set_now):
    set_now(NOW)
    return {
        "title": "Morning yoga",
        "description": "All levels",
        "instructorId": make_user("instructor").id,
        "weekdays": [1, 3],
        "localTime": "07:00",
        "durationMinutes": 60,
        "capacity": 12,
        "creditCost": 2,
        "startDate": "2026-01-05",
        "count": 4,
    }


def create_series(admin, payload):
    response = admin.post(SERIES_URL, payload)
    assert response.status_code == 201, response.json()
    body = response.json()
    return ClassSeries.objects.get(pk=body["id"]), body["classIds"]


@pytest.mark.parametrize("role,status", [("admin", 201), ("instructor", 403), ("member", 403)])
def test_create_series_authorization(auth, series_payload, role, status):
    assert auth(role).post(SERIES_URL, series_payload).status_code == status
    assert ClassSeries.objects.count() == (1 if status == 201 else 0)


@pytest.mark.parametrize("role,status", [("admin", 200), ("instructor", 403), ("member", 403)])
@pytest.mark.parametrize("scope", ["one", "future"])
def test_edit_class_scope_authorization(auth, series_payload, role, status, scope):
    _, class_ids = create_series(auth("admin"), series_payload)
    response = auth(role).patch(
        f"/api/admin/classes/{class_ids[0]}?scope={scope}", {"title": "Changed"}
    )
    assert response.status_code == status
    titles = list(StudioClass.objects.order_by("id").values_list("title", flat=True))
    affected = (len(class_ids) if scope == "future" else 1) if status == 200 else 0
    assert titles == ["Changed"] * affected + [series_payload["title"]] * (4 - affected)


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"count": 0}, "count"),
        ({"count": 10**10}, "count"),
        ({"count": None}, "count"),
        ({"endDate": "2026-01-30"}, "endDate"),
        ({"weekdays": []}, "weekdays"),
        ({"weekdays": [0]}, "weekdays"),
        ({"weekdays": [8]}, "weekdays"),
        ({"weekdays": [0, 8]}, "weekdays"),
        ({"weekdays": [1, 1]}, "weekdays"),
        ({"localTime": "7:00"}, "localTime"),
        ({"localTime": "24:00"}, "localTime"),
        ({"localTime": "07:00:00"}, "localTime"),
    ],
)
def test_series_validation(auth, series_payload, overrides, field):
    response = auth("admin").post(SERIES_URL, {**series_payload, **overrides})
    assert response.status_code == 422
    assert field in response.json()["error"]["fields"]
    assert not StudioClass.objects.exists()


@pytest.mark.parametrize("end_date", [None, "2026-01-04"])
def test_series_requires_valid_end_limit(auth, series_payload, end_date):
    series_payload.pop("count")
    if end_date is not None:
        series_payload["endDate"] = end_date
    response = auth("admin").post(SERIES_URL, series_payload)
    assert response.status_code == 422
    assert "endDate" in response.json()["error"]["fields"]


def test_count_horizon_extends_without_recreating_deleted_or_duplicate_classes(
    auth, series_payload, set_now
):
    admin = auth("admin")
    template, class_ids = create_series(admin, {**series_payload, "count": 19})
    assert len(class_ids) == 16
    assert template.classes.first().starts_at == datetime(2026, 1, 5, 0, tzinfo=UTC)
    assert template.classes.last().series_date == date(2026, 2, 25)
    assert admin.delete(f"/api/admin/classes/{class_ids[-1]}").status_code == 200

    set_now(NOW + timedelta(days=2))
    assert run_due_jobs() == 1
    assert template.classes.last().series_date == date(2026, 3, 2)
    assert extend_horizon() == 0

    set_now(NOW + timedelta(days=16))
    assert extend_horizon() == 2
    assert template.classes.last().series_date == date(2026, 3, 9)
    assert template.classes.count() == 18
    assert not template.classes.filter(series_date=date(2026, 2, 25)).exists()
    assert extend_horizon() == 0


def test_end_date_is_inclusive_and_far_future_series_waits_for_horizon(
    auth, series_payload, set_now
):
    series_payload.pop("count")
    series_payload.update(startDate="2026-03-01", endDate="2026-03-09")
    template, class_ids = create_series(auth("admin"), series_payload)
    assert class_ids == []
    set_now(NOW + timedelta(days=14))
    assert extend_horizon() == 3
    assert list(template.classes.values_list("series_date", flat=True)) == [
        date(2026, 3, 2),
        date(2026, 3, 4),
        date(2026, 3, 9),
    ]


def test_elapsed_slots_count_but_are_not_materialized(auth, series_payload):
    series_payload.update(startDate="2025-12-31", localTime="00:00", count=3)
    template, class_ids = create_series(auth("admin"), series_payload)
    assert len(class_ids) == 1
    assert template.classes.get().series_date == date(2026, 1, 7)


def test_recurrence_keeps_local_time_across_dst(auth, series_payload, settings, set_now):
    settings.STUDIO_TIMEZONE = "America/New_York"
    set_now(datetime(2026, 3, 1, tzinfo=UTC))
    series_payload.update(weekdays=[7], startDate="2026-03-01", count=3)
    template, _ = create_series(auth("admin"), series_payload)
    assert [clock.iso(cls.starts_at) for cls in template.classes.all()] == [
        "2026-03-01T07:00:00-05:00",
        "2026-03-08T07:00:00-04:00",
        "2026-03-15T07:00:00-04:00",
    ]


def test_future_edit_from_dst_overlap_rolls_gap_forward(auth, series_payload, settings, set_now):
    settings.STUDIO_TIMEZONE = "Europe/Dublin"
    set_now(datetime(2026, 10, 24, tzinfo=UTC))
    series_payload.pop("count")
    series_payload.update(weekdays=[7], startDate="2026-10-25", endDate="2027-03-28")
    admin = auth("admin")
    template, class_ids = create_series(admin, series_payload)

    set_now(datetime(2027, 3, 21, tzinfo=UTC))
    extend_horizon()
    second_instant = "2026-10-25T01:30:00+00:00"
    response = admin.patch(
        f"/api/admin/classes/{class_ids[0]}?scope=future", {"startsAt": second_instant}
    )

    assert response.status_code == 200
    assert response.json()["startsAt"] == second_instant
    gap_class = template.classes.get(series_date=date(2027, 3, 28))
    assert clock.iso(gap_class.starts_at) == "2027-03-28T02:30:00+01:00"


@pytest.mark.parametrize(
    "changes",
    [
        {"startsAt": "2026-01-07T09:00:00+07:00"},
        {"durationMinutes": 75},
        {"capacity": 14},
        {"creditCost": 3},
    ],
)
def test_future_protected_change_lists_booked_classes_and_rolls_back(
    auth, make_user, grant_credits, series_payload, changes
):
    admin = auth("admin")
    template, class_ids = create_series(admin, {**series_payload, "count": 18})
    member = make_user()
    grant_credits(member, 10)
    bookings.book(member, class_ids[0])
    bookings.book(member, class_ids[2])
    cancelled = bookings.book(member, class_ids[3])
    bookings.cancel_booking(member, cancelled.id)
    assert Booking.objects.get(pk=cancelled.id).status == Booking.Status.CANCELLED
    before = list(template.classes.values())
    template_before = ClassSeries.objects.values().get(pk=template.pk)

    response = admin.patch(
        f"/api/admin/classes/{class_ids[1]}?scope=future", {**changes, "title": "Not applied"}
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "SERIES_EDIT_CONFLICT"
    assert response.json()["error"]["conflictingClassIds"] == [class_ids[2]]
    assert list(template.classes.values()) == before
    assert ClassSeries.objects.values().get(pk=template.pk) == template_before


@pytest.mark.parametrize(
    "notice,status",
    [
        (timedelta(days=2), Booking.Status.CANCELLED),
        (timedelta(hours=3), Booking.Status.LATE_CANCELLED),
    ],
)
def test_future_protected_change_allows_cancelled_bookings(
    auth, make_user, grant_credits, series_payload, set_now, notice, status
):
    admin = auth("admin")
    template, class_ids = create_series(admin, series_payload)
    member = make_user()
    grant_credits(member, 2)
    booking = bookings.book(member, class_ids[1])
    set_now(booking.studio_class.starts_at - notice)
    assert bookings.cancel_booking(member, booking.id).status == status

    response = admin.patch(f"/api/admin/classes/{class_ids[1]}?scope=future", {"capacity": 14})

    assert response.status_code == 200
    assert list(template.classes.values_list("capacity", flat=True)) == [12, 14, 14, 14]


def test_future_metadata_updates_booked_classes_but_does_not_change_earlier_occurrences(
    auth, make_user, grant_credits, series_payload
):
    admin = auth("admin")
    template, class_ids = create_series(admin, series_payload)
    member = make_user()
    grant_credits(member, 2)
    bookings.book(member, class_ids[-1])
    new_instructor = make_user("instructor")
    response = admin.patch(
        f"/api/admin/classes/{class_ids[1]}?scope=future",
        {"title": "Flow", "description": "Intermediate", "instructorId": new_instructor.id},
    )
    assert response.status_code == 200
    classes = list(template.classes.all())
    assert (classes[0].title, classes[0].description, classes[0].instructor_id) == (
        series_payload["title"],
        series_payload["description"],
        series_payload["instructorId"],
    )
    for cls in classes[1:]:
        assert (cls.title, cls.description, cls.instructor_id) == (
            "Flow",
            "Intermediate",
            new_instructor.id,
        )
    assert classes[-1].bookings.count() == 1


def test_future_update_changes_time_and_defaults_for_new_occurrences(auth, series_payload, set_now):
    admin = auth("admin")
    template, class_ids = create_series(admin, {**series_payload, "count": 18})
    response = admin.patch(
        f"/api/admin/classes/{class_ids[1]}?scope=future",
        {
            "title": "Evening yoga",
            "startsAt": "2026-01-08T19:30:00+07:00",
            "capacity": 14,
            "creditCost": 3,
            "durationMinutes": 75,
        },
    )
    assert response.status_code == 200
    assert response.json()["startsAt"] == "2026-01-08T19:30:00+07:00"
    assert clock.iso(template.classes.get(pk=class_ids[0]).starts_at) == (
        "2026-01-05T07:00:00+07:00"
    )
    assert clock.iso(template.classes.get(pk=class_ids[2]).starts_at) == (
        "2026-01-13T19:30:00+07:00"
    )

    set_now(NOW + timedelta(days=14))
    assert extend_horizon() == 2
    last = template.classes.last()
    assert clock.iso(last.starts_at) == "2026-03-05T19:30:00+07:00"
    assert (last.title, last.duration_minutes, last.capacity, last.credit_cost) == (
        "Evening yoga",
        75,
        14,
        3,
    )


def test_invalid_scope_does_not_change_a_class(auth, make_class):
    cls = make_class()
    response = auth("admin").patch(f"/api/admin/classes/{cls.pk}?scope=all", {"title": "Changed"})
    assert response.status_code == 422
    assert "scope" in response.json()["error"]["fields"]
    assert StudioClass.objects.get(pk=cls.pk).title == cls.title
