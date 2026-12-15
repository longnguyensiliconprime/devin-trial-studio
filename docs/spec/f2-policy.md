# F2 — Cancellation policy, attendance and no-shows

This feature extends [docs/spec/v1.md](v1.md) and [docs/spec/f1-waitlist.md](f1-waitlist.md) (issue #8).

## Cancellation refunds

Refund amounts depend on how much notice the member gives before `startsAt`:

- at least 24 hours: 100% of `creditsPaid`, and the booking becomes `cancelled`;
- at least 2 hours but under 24 hours: 50%, rounded down to a whole credit;
- under 2 hours: no refund.

A member cancellation with anything less than a full refund becomes `late_cancelled`.
All member cancellations free the spot immediately, subject to the waitlist-offer rule in
[docs/spec/f1-waitlist.md](f1-waitlist.md). Studio cancellations always remain full refunds.
The web cancel confirmation shows the refund that will apply in
`data-testid="cancel-refund-preview"`. If a refund boundary passes while that form is open,
the member is shown the lower updated amount and must confirm again; the API keeps its normal
cancellation behavior.
`GET /api/me/bookings` shows every booking's status (`booked`, `cancelled`, `late_cancelled`, `attended`, `no_show`) and `refundedCredits`.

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
- Waitlist promotion and waitlist offers skip suspended members; they keep their place in line. Accepting an offer also returns `BOOKING_SUSPENDED` while the suspension is active.
- If a studio cancellation voids a pre-start no-show, the suspension penalty is recalculated under the same member lock; a suspension that is no longer supported by three qualifying no-shows is removed.
- `DELETE /api/admin/members/{id}/suspension` (admin) lifts the suspension.
