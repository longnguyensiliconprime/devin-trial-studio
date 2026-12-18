# F3-A — Recurring classes

This feature extends [docs/spec/v1.md](v1.md) (issue #10).

## Scheduling

- Admins create a series with `POST /api/admin/series`. Weekdays are ISO weekdays (Monday = 1,
  Sunday = 7), and `localTime` is a 24-hour `HH:MM` in `STUDIO_TIMEZONE`.
- The recurrence starts on or after `startDate` and ends at the inclusive `endDate` or after
  `count` matching occurrences. Exactly one limit is required. Elapsed slots count toward
  `count` but are not created.
- Creation and the background worker populate up to eight weeks of local calendar dates
  (today through today + 55 days). The worker does not duplicate occurrences or recreate
  individually deleted classes. At DST gaps, a nonexistent time moves forward by the gap;
  at overlaps, recurring occurrences use the first matching instant.

## Editing

- `PATCH /api/admin/classes/{id}?scope=one` (the default) edits just the selected class.
- `scope=future` edits the selected class, later scheduled occurrences in series order, and
  defaults for occurrences not yet created. A standalone class has no later occurrences.
  A `startsAt` update sets the new studio-local time and applies the same calendar-day shift
  from the original series date to subsequent slots.
- If any affected class with a non-cancelled booking would change duration, capacity,
  or credit cost, the API returns 409 `SERIES_EDIT_CONFLICT` with
  `conflictingClassIds` and applies none of the changes. Cancelled and late-cancelled
  bookings do not count. Title and description changes are not blocked by bookings.
  Instructor and start-time changes follow the [F3-B rules](f3-b.md).
