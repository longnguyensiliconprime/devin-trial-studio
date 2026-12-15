# F1 — Waitlist for full classes

This feature extends [docs/spec/v1.md](v1.md) (issue #6).

When a class is full, members can join its waitlist instead of failing.

- POST /api/classes/{id}/waitlist (member): allowed only when spotsLeft = 0 (otherwise 409 CLASS_NOT_FULL); no credits taken; returns {entryId, position}. Already booked -> 409 ALREADY_BOOKED; already waitlisted -> 409 ALREADY_WAITLISTED.
- DELETE /api/waitlist/{entryId} (owner) leaves the waitlist.
- GET /api/me/waitlist lists my entries with their current position. GET /api/admin/classes/{id}/waitlist (admin) lists the line in order; the instructor roster shows it too.
- When a spot frees up (a booking is cancelled, or the admin raises capacity), the first member in line who has enough credits is booked automatically: credits deducted, the normal booking email plus an email "Bạn đã có chỗ trong lớp". Members without enough credits are skipped, stay in line, and get one email "Không đủ credit để nhận chỗ" per class.
- Promotion happens immediately on the freeing action, not in a job, and is concurrency-safe: simultaneous cancellations never overfill the class and never promote the same member twice.
- When the class starts, the remaining entries are closed and those members get "Lớp đã bắt đầu, bạn chưa có chỗ" (job).
- UI: btn-join-waitlist on full class rows; waitlist-position and btn-leave-waitlist on /me.
- Add this feature to docs/spec/f1-waitlist.md. Done when your tests and CI are green and the PR is open.
