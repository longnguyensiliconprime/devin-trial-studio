# Studio Booking API

## F3-A: Recurring classes

### POST /api/admin/series

Admin only. `weekdays` uses Monday = 1 through Sunday = 7. `localTime` and the dates use
`STUDIO_TIMEZONE`. Provide exactly one of inclusive `endDate` or positive `count`.
Out-of-range weekdays return 422 with a validation message under `error.fields.weekdays`.

Example request (when the dates are within the rolling eight-week horizon):

```json
{
  "title": "Morning yoga",
  "description": "All levels",
  "instructorId": 7,
  "weekdays": [1, 3],
  "localTime": "07:00",
  "durationMinutes": 60,
  "capacity": 12,
  "creditCost": 2,
  "startDate": "2030-04-01",
  "count": 2
}
```

**201 Created** — `id` is the series ID; `classIds` contains just the class IDs created now.

```json
{"id": 3, "classIds": [42, 43]}
```

An instructor overlap rejects the entire request with 409 `INSTRUCTOR_CONFLICT`
(see [F3-B](#f3-b-changes-to-a-booked-class)).

### PATCH /api/admin/classes/{id}?scope=one|future

Admin only. Omit `scope` or use `scope=one` to edit one class. With `scope=future`, edit the
selected class and subsequent scheduled occurrences and update the series defaults going
forward. Accepts the existing class fields, including `startsAt` (ISO 8601 with offset).

Example request: `PATCH /api/admin/classes/42?scope=future`

```json
{"title": "Morning yoga flow", "startsAt": "2030-04-01T08:00:00+07:00"}
```

**200 OK** — returns the selected class.

```json
{
  "id": 42,
  "title": "Morning yoga flow",
  "description": "All levels",
  "instructorId": 7,
  "instructor": {"id": 7, "fullName": "Mai Nguyen"},
  "startsAt": "2030-04-01T08:00:00+07:00",
  "endsAt": "2030-04-01T09:00:00+07:00",
  "durationMinutes": 60,
  "capacity": 12,
  "creditCost": 2,
  "bookedCount": 0,
  "spotsLeft": 12,
  "status": "scheduled"
}
```

**409 Conflict** — if an affected class with a non-cancelled booking would change start time,
duration, capacity, or credit cost, the entire request is rejected. Bookings with status
`cancelled` or `late_cancelled` do not block the change. Successful schedule changes
follow the [F3-B overlap and notification rules](#f3-b-changes-to-a-booked-class).

```json
{
  "error": {
    "code": "SERIES_EDIT_CONFLICT",
    "message": "Một số lớp trong chuỗi đã có lượt đặt.",
    "conflictingClassIds": [43]
  }
}
```

## F3-B: Changes to a booked class

### POST /api/admin/classes

Admin only. Creates a class (201) unless its time overlaps another scheduled class for
that instructor. Classes can meet at their start/end boundary.

Request:

```http
POST /api/admin/classes
Content-Type: application/json

{"title":"Yoga sáng","instructorId":7,"startsAt":"2030-03-14T07:00:00+07:00","durationMinutes":60,"capacity":12,"creditCost":2}
```

Example response when the instructor is already teaching at that time, **409 Conflict**:

```json
{"error":{"code":"INSTRUCTOR_CONFLICT","message":"Giảng viên đã có lớp trùng giờ."}}
```

### PATCH /api/admin/classes/{id}

Admin only. Edits a class. Changing the instructor or time emails booked and waitlisted
members, including members whose bookings are marked `attended` or `no_show`.
A start-time move greater than 60 minutes opens the 48-hour refund window for active
bookings and waitlist entries. An overlapping instructor assignment returns the same
409 `INSTRUCTOR_CONFLICT` as creation.

Request:

```http
PATCH /api/admin/classes/42
Content-Type: application/json

{"startsAt":"2030-03-14T09:00:00+07:00"}
```

Example response, **200 OK**:

```json
{
  "id": 42,
  "title": "Yoga sáng",
  "description": "",
  "instructorId": 7,
  "instructor": {"id": 7, "fullName": "Nguyễn An"},
  "startsAt": "2030-03-14T09:00:00+07:00",
  "endsAt": "2030-03-14T10:00:00+07:00",
  "durationMinutes": 60,
  "capacity": 12,
  "creditCost": 2,
  "bookedCount": 1,
  "spotsLeft": 11,
  "status": "scheduled"
}
```

### POST /api/admin/series

Admin only. If any occurrence generated within the current eight-week horizon overlaps
a scheduled class for its instructor or another occurrence in the request, neither the
series nor any of its occurrences is created.

```http
POST /api/admin/series
Content-Type: application/json

{"title":"Yoga sáng","instructorId":7,"weekdays":[1,3],"localTime":"07:00","startDate":"2030-04-01","count":2,"durationMinutes":60,"capacity":12,"creditCost":2}
```

Example response, **409 Conflict**:

```json
{"error":{"code":"INSTRUCTOR_CONFLICT","message":"Giảng viên đã có lớp trùng giờ."}}
```

### PATCH /api/admin/classes/{id}?scope=future

Admin only. Instructor edits notify booked and waitlisted members. Start-time edits are
blocked by non-cancelled bookings with 409 `SERIES_EDIT_CONFLICT`; when allowed, they
notify waitlisted members and apply the same refund window as single-class edits.
If any resulting occurrence overlaps another scheduled class for its instructor, no
occurrences or defaults are changed.

```http
PATCH /api/admin/classes/42?scope=future
Content-Type: application/json

{"startsAt":"2030-04-01T09:00:00+07:00","instructorId":8}
```

Example response, **409 Conflict**:

```json
{"error":{"code":"INSTRUCTOR_CONFLICT","message":"Giảng viên đã có lớp trùng giờ."}}
```

### DELETE /api/bookings/{id}

Member only; the member must own the booking. Cancelling before the new start time and
within the schedule-change refund window returns all credits paid. `refundReason` is
omitted when the standard refund tiers apply.

Request (no body):

```http
DELETE /api/bookings/93
```

Example response for a schedule-change refund, **200 OK**:

```json
{
  "id": 93,
  "status": "cancelled",
  "creditsPaid": 2,
  "refundedCredits": 2,
  "createdAt": "2030-03-12T07:00:00+07:00",
  "cancelledAt": "2030-03-14T08:00:00+07:00",
  "cancelReason": "member",
  "refundReason": "SCHEDULE_CHANGED",
  "attendanceMarkedAt": null,
  "classId": 42,
  "class": {
    "id": 42,
    "title": "Yoga sáng",
    "description": "",
    "instructorId": 7,
    "instructor": {"id": 7, "fullName": "Nguyễn An"},
    "startsAt": "2030-03-14T09:00:00+07:00",
    "endsAt": "2030-03-14T10:00:00+07:00",
    "durationMinutes": 60,
    "capacity": 12,
    "creditCost": 2,
    "bookedCount": 0,
    "spotsLeft": 12,
    "status": "scheduled"
  }
}
```

## F3-C: Calendar

### `POST /api/me/calendar-token`

Creates or rotates the caller's private calendar URL. Requires a member bearer token;
admins and instructors receive `403 Forbidden`. No request body is required.

```http
POST /api/me/calendar-token HTTP/1.1
Host: studio.example
Authorization: Bearer <member-access-token>
Content-Length: 0
```

```http
HTTP/1.1 200 OK
Content-Type: application/json

{"url":"https://studio.example/cal/<calendar-token>.ics"}
```

### `GET /cal/{token}.ics`

The calendar token in the URL grants access; no API bearer token is required.
Unknown and rotated-out tokens receive `404 Not Found`. Keep the URL private.

```http
GET /cal/<calendar-token>.ics HTTP/1.1
Host: studio.example
```

```http
HTTP/1.1 200 OK
Content-Type: text/calendar; charset=utf-8; method=PUBLISH

BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Studio Booking//Calendar//EN
METHOD:PUBLISH
BEGIN:VEVENT
UID:booking-42@studio.local
DTSTAMP:20270109T000000Z
DTSTART:20270111T000000Z
DTEND:20270111T010000Z
SUMMARY:Yoga cơ bản
LOCATION:Studio
END:VEVENT
END:VCALENDAR
```
