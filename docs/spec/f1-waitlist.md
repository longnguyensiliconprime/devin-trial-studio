# F1 — Waitlist for full classes

This feature extends [docs/spec/v1.md](v1.md) (issue #6).

When a class is full, members can join its waitlist instead of failing.

- POST /api/classes/{id}/waitlist (member): allowed only when spotsLeft = 0 (otherwise 409 CLASS_NOT_FULL); no credits taken; returns {entryId, position}. Already booked -> 409 ALREADY_BOOKED; already waitlisted -> 409 ALREADY_WAITLISTED.
- DELETE /api/waitlist/{entryId} (owner) leaves the waitlist.
- GET /api/me/waitlist lists my entries with their current position. GET /api/admin/classes/{id}/waitlist (admin) lists the line in order; the instructor roster shows it too.
- When a spot frees up (a booking is cancelled, or the admin raises capacity) more than 2 hours before class start, the first eligible member in line is booked automatically: credits deducted, the normal booking email plus an email "Bạn đã có chỗ trong lớp". Members without enough credits are skipped, stay in line, and get one email "Không đủ credit để nhận chỗ" per class. Suspended members are also skipped.
- Within 2 hours of class start a freed spot is offered instead of being auto-booked. The first eligible member in line receives an email "Có chỗ trống — xác nhận trong 30 phút" with a confirmation link. The offer holds the spot for 30 minutes, so direct bookings cannot take it.
- `POST /api/waitlist/{entryId}/accept` accepts an active offer, creates the booking and deducts credits at acceptance time. After the 30-minute deadline it returns 409 `OFFER_EXPIRED`. The usual class-start cutoff still applies, so an offer cannot be accepted once the class has started.
- A background job expires unanswered offers, closes that entry and immediately passes an offer (never an automatic booking) to the next eligible member in line, even if the class was postponed beyond the 2-hour cutoff after the first offer was created.
- Promotion and offers happen immediately on the freeing action (apart from offer expiry, which is a job) and are concurrency-safe: simultaneous cancellations never overfill the class and never promote or offer the same member twice.
- When the class starts, the remaining entries are closed and those members get "Lớp đã bắt đầu, bạn chưa có chỗ" (job).
- UI: btn-join-waitlist on full class rows; waitlist-position, btn-leave-waitlist and (while an offer is active) an accept action on /me.
- Add this feature to docs/spec/f1-waitlist.md. Done when your tests and CI are green and the PR is open.
