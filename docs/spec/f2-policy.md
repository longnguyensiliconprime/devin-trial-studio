# F2 — Cancellation policy, attendance and no-shows

This feature extends [docs/spec/v1.md](v1.md) and [docs/spec/f1-waitlist.md](f1-waitlist.md) (issue #8).

## Late cancellation

- A member cancelling 12 hours or more before `startsAt` receives a full credit refund; the booking becomes `cancelled`.
- A member cancelling less than 12 hours before `startsAt` receives no refund; the booking becomes `late_cancelled`.
- Both kinds of member cancellation free the spot immediately, so normal waitlist promotion still happens.
- Studio cancellations always remain full refunds.
- `GET /api/me/bookings` shows every booking's status (`booked`, `cancelled`, `late_cancelled`, `attended`, `no_show`) and `refundedCredits`.

## Attendance

- The attendance window opens 15 minutes before class start and closes when the class has been over for 24 hours.
- `PUT /api/instructor/classes/{id}/attendance` with `{bookingId, status}` marks a booking `attended` or `no_show`. The class's instructor and admins may use it.
- Outside the window the endpoint returns 409 `ATTENDANCE_WINDOW_CLOSED`.
- The instructor roster keeps un-cancelled bookings visible and exposes `btn-mark-attended` and `btn-mark-noshow` on each `roster-row`.
- A background job marks every still-unmarked booking `attended` once the class has been over for 24 hours.

## No-show penalty

- A member's 3rd `no_show` within a rolling 30-day period suspends booking for 7 days from that 3rd no-show.
- While suspended, `POST /api/classes/{id}/bookings` returns 409 `BOOKING_SUSPENDED` with `suspendedUntil` in the error object.
- The member is emailed "Tài khoản tạm khóa đặt lớp" once when the suspension starts.
- Waitlist promotion skips suspended members; they keep their place in line.
- `DELETE /api/admin/members/{id}/suspension` (admin) lifts the suspension.
