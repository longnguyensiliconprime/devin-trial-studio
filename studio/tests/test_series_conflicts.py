from datetime import UTC, date, datetime, timedelta

import pytest

from bookings.models import ScheduleChangeGrace
from core import clock
from studio.models import ClassSeries, StudioClass
from studio.series import extend_horizon

pytestmark = pytest.mark.django_db

SERIES_URL = "/api/admin/series"
NOW = datetime(2030, 1, 6, 17, tzinfo=UTC)


@pytest.fixture
def series_payload(make_user, set_now):
    set_now(NOW)
    return {
        "title": "Yoga",
        "instructorId": make_user("instructor").id,
        "weekdays": [1],
        "localTime": "07:00",
        "startDate": "2030-01-07",
        "count": 3,
        "durationMinutes": 60,
        "capacity": 2,
        "creditCost": 3,
    }


def create_series(admin, payload):
    response = admin.post(SERIES_URL, payload)
    assert response.status_code == 201, response.json()
    return ClassSeries.objects.get(pk=response.json()["id"])


def assert_instructor_conflict(response):
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "INSTRUCTOR_CONFLICT"


def test_create_series_rolls_back_if_a_later_occurrence_overlaps(auth, make_class, series_payload):
    conflict = make_class(
        instructor_id=series_payload["instructorId"],
        starts_at=datetime(2030, 1, 14, 0, 30, tzinfo=UTC),
    )
    assert_instructor_conflict(auth("admin").post(SERIES_URL, series_payload))
    assert not ClassSeries.objects.exists()
    assert list(StudioClass.objects.all()) == [conflict]


def test_create_series_rejects_occurrences_that_resolve_to_the_same_instant(
    auth,
    series_payload,
    settings,
    set_now,
):
    settings.STUDIO_TIMEZONE = "Pacific/Apia"
    set_now(datetime(2011, 12, 27, tzinfo=UTC))
    # Apia skipped Dec 30, 2011. Both local slots resolve to Dec 31.
    payload = {**series_payload, "startDate": "2011-12-30", "weekdays": [5, 6], "count": 2}
    assert_instructor_conflict(auth("admin").post(SERIES_URL, payload))
    assert not ClassSeries.objects.exists()
    assert not StudioClass.objects.exists()


@pytest.mark.parametrize("field", ["startsAt", "instructorId", "durationMinutes"])
def test_future_overlap_rolls_back_all_occurrences_and_defaults(
    auth,
    make_class,
    mailoutbox,
    series_payload,
    field,
):
    admin = auth("admin")
    template = create_series(admin, series_payload)
    first, second, _ = template.classes.all()
    if field == "startsAt":
        make_class(instructor=template.instructor, starts_at=second.starts_at + timedelta(hours=3))
        patch = {field: clock.iso(first.starts_at + timedelta(hours=3))}
    elif field == "instructorId":
        other = make_class(starts_at=second.starts_at)
        patch = {field: other.instructor_id}
    else:
        make_class(instructor=template.instructor, starts_at=second.ends_at)
        patch = {field: 90}

    before = list(template.classes.values())
    defaults_before = ClassSeries.objects.values().get(pk=template.pk)
    response = admin.patch(
        f"/api/admin/classes/{first.pk}?scope=future", {**patch, "title": "Not applied"}
    )
    assert_instructor_conflict(response)
    assert list(template.classes.values()) == before
    assert ClassSeries.objects.values().get(pk=template.pk) == defaults_before
    assert not mailoutbox


def test_future_duration_change_reports_booked_classes_before_instructor_overlap(
    auth, grant_credits, make_class, series_payload
):
    admin, member = auth("admin"), auth("member")
    template = create_series(admin, series_payload)
    first, second, _ = template.classes.all()
    grant_credits(member.user, second.credit_cost)
    assert member.post(f"/api/classes/{second.pk}/bookings").status_code == 201
    make_class(instructor=template.instructor, starts_at=second.ends_at)

    response = admin.patch(f"/api/admin/classes/{first.pk}?scope=future", {"durationMinutes": 90})
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "SERIES_EDIT_CONFLICT"
    assert error["conflictingClassIds"] == [second.pk]
    assert list(template.classes.values_list("duration_minutes", flat=True)) == [60] * 3


def test_future_edit_checks_final_schedule_not_rows_that_will_move(auth, series_payload):
    admin = auth("admin")
    template = create_series(admin, series_payload)
    first, second, third = template.classes.all()
    response = admin.patch(
        f"/api/admin/classes/{first.pk}?scope=future", {"startsAt": clock.iso(second.starts_at)}
    )
    assert response.status_code == 200
    assert list(template.classes.values_list("starts_at", flat=True)) == [
        second.starts_at,
        third.starts_at,
        third.starts_at + timedelta(days=7),
    ]


def test_horizon_skips_and_logs_conflict_but_creates_other_due_slots(
    auth,
    make_class,
    series_payload,
    set_now,
    caplog,
):
    template = create_series(auth("admin"), {**series_payload, "count": 10})
    assert template.classes.count() == 8
    assert template.next_date == date(2030, 3, 4)
    make_class(
        instructor=template.instructor,
        starts_at=datetime(2030, 3, 4, 0, 30, tzinfo=UTC),
    )
    set_now(NOW + timedelta(weeks=2))
    assert extend_horizon() == 1
    assert (
        f"Skipping series {template.pk} occurrence 2030-03-04: INSTRUCTOR_CONFLICT" in caplog.text
    )
    assert not template.classes.filter(series_date=date(2030, 3, 4)).exists()
    assert template.classes.filter(series_date=date(2030, 3, 11)).exists()
    assert extend_horizon() == 0


def test_future_start_change_with_later_booking_changes_nothing_and_sends_no_emails(
    auth, series_payload, grant_credits, mailoutbox, django_capture_on_commit_callbacks
):
    admin, member = auth("admin"), auth("member")
    template = create_series(admin, series_payload)
    first, second, _ = template.classes.all()
    grant_credits(member.user, second.credit_cost)
    assert member.post(f"/api/classes/{second.pk}/bookings").status_code == 201
    mailoutbox.clear()
    before = list(template.classes.values())
    defaults_before = ClassSeries.objects.values().get(pk=template.pk)

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        response = admin.patch(
            f"/api/admin/classes/{first.pk}?scope=future",
            {"startsAt": clock.iso(first.starts_at + timedelta(hours=3))},
        )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "SERIES_EDIT_CONFLICT"
    assert error["conflictingClassIds"] == [second.pk]
    assert list(template.classes.values()) == before
    assert ClassSeries.objects.values().get(pk=template.pk) == defaults_before
    assert not ScheduleChangeGrace.objects.exists()
    assert not callbacks
    assert not mailoutbox


def test_future_instructor_change_notifies_booked_and_waitlisted_members(
    auth,
    make_user,
    series_payload,
    grant_credits,
    mailoutbox,
    django_capture_on_commit_callbacks,
):
    admin, first_member, second_member, waiting = (
        auth("admin"),
        auth("member"),
        auth("member"),
        auth("member"),
    )
    template = create_series(admin, {**series_payload, "capacity": 1})
    first, second, third = template.classes.all()
    for member, cls in [(first_member, first), (second_member, second)]:
        grant_credits(member.user, cls.credit_cost)
        assert member.post(f"/api/classes/{cls.pk}/bookings").status_code == 201
    assert waiting.post(f"/api/classes/{second.pk}/waitlist").status_code == 201
    mailoutbox.clear()

    replacement = make_user("instructor", full_name="New teacher")
    with django_capture_on_commit_callbacks(execute=True):
        response = admin.patch(
            f"/api/admin/classes/{second.pk}?scope=future",
            {"instructorId": replacement.pk},
        )
    assert response.status_code == 200
    first.refresh_from_db()
    third.refresh_from_db()
    assert first.instructor_id == template.instructor_id
    assert third.instructor_id == replacement.pk
    assert {message.to[0] for message in mailoutbox} == {
        second_member.user.email,
        waiting.user.email,
    }
    assert len(mailoutbox) == 2
    for message in mailoutbox:
        assert message.subject == "Lớp học có thay đổi"
        assert f"{template.instructor.full_name} → {replacement.full_name}" in message.body
    assert not ScheduleChangeGrace.objects.exists()


def test_future_start_change_notifies_waitlisted_member_and_grants_refund(
    auth, series_payload, grant_credits, set_now, mailoutbox, django_capture_on_commit_callbacks
):
    admin, owner, waiting = auth("admin"), auth("member"), auth("member")
    template = create_series(admin, {**series_payload, "capacity": 1})
    first, second, _ = template.classes.all()
    for member in (owner, waiting):
        grant_credits(member.user, second.credit_cost)
    booking = owner.post(f"/api/classes/{second.pk}/bookings")
    assert booking.status_code == 201
    entry = waiting.post(f"/api/classes/{second.pk}/waitlist")
    assert entry.status_code == 201
    set_now(second.starts_at - timedelta(hours=1))
    assert owner.delete(f"/api/bookings/{booking.json()['id']}").status_code == 200
    mailoutbox.clear()

    shift = timedelta(hours=3)
    with django_capture_on_commit_callbacks(execute=True):
        response = admin.patch(
            f"/api/admin/classes/{first.pk}?scope=future",
            {"startsAt": clock.iso(first.starts_at + shift)},
        )
    assert response.status_code == 200
    (notice,) = mailoutbox
    assert notice.to == [waiting.user.email]
    assert notice.subject == "Lớp học có thay đổi"
    old_start, new_start = (
        clock.format_vi(second.starts_at),
        clock.format_vi(second.starts_at + shift),
    )
    assert f"{old_start} → {new_start}" in notice.body

    accepted = waiting.post(f"/api/waitlist/{entry.json()['entryId']}/accept")
    assert accepted.status_code == 200
    response = waiting.delete(f"/api/bookings/{accepted.json()['id']}")
    assert response.status_code == 200
    assert response.json()["refundReason"] == "SCHEDULE_CHANGED"
    assert response.json()["refundedCredits"] == second.credit_cost
