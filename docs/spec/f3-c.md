# F3-C — Calendar

This feature extends [docs/spec/v1.md](v1.md) (issue #12).

- Members use `POST /api/me/calendar-token` to create or rotate their private feed URL.
  The old URL returns 404 immediately after rotation.
- `GET /cal/{token}.ics` uses the token in the URL as its only credential. It returns
  one event per non-cancelled booking for a scheduled class, with a stable booking UID,
  UTC start and end times, the class title as the summary, and `Studio` as the location.
- Booking confirmation emails carry a single-event `booking.ics` attachment with the
  same UID as the feed event.
