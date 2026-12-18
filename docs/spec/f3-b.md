# F3-B — Changes to a booked class

This feature extends [the cancellation policy](f2-policy.md) (issue #11).

- When an admin changes the instructor or class time, members with a current booking or
  waitlist entry receive “Lớp học có thay đổi”, showing the old and new values.
  Bookings already marked `attended` or `no_show` still receive the notice but cannot
  be cancelled.
- Moving the start more than 60 minutes earlier or later gives those members 48 hours
  from the edit to cancel an active booking for a full refund, regardless of the usual tiers.
  The booking must still be cancelled before the class starts. The window also applies if
  a notified waitlisted member gets a booking after the edit. The cancellation response
  includes `refundReason: "SCHEDULE_CHANGED"` when the window applies.
- Creating or rescheduling a class into an instructor's existing class returns
  409 `INSTRUCTOR_CONFLICT`. Cancelled classes do not block the instructor, and one class
  may start exactly when another ends.
- A series create or `scope=future` edit rejects all changes if any generated or moved
  occurrence overlaps another class for the same instructor. Successful instructor edits
  notify affected members. Series start-time edits remain subject to the
  [F3-A booking restriction](f3-a.md#editing); when allowed, they notify waitlisted
  members and apply the same refund window as single-class edits.
  The horizon worker logs and skips a conflicting slot without blocking later slots.
