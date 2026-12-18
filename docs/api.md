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
`cancelled` or `late_cancelled` do not block the change. Metadata-only changes are allowed.

```json
{
  "error": {
    "code": "SERIES_EDIT_CONFLICT",
    "message": "Một số lớp trong chuỗi đã có lượt đặt.",
    "conflictingClassIds": [43]
  }
}
```
