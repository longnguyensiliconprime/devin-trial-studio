# Decisions

Choices made where the specification (docs/spec/v1.md) is silent.

## Libraries
| Library | Why |
|---|---|
| Django 5.2, djangorestframework, psycopg[binary] 3, gunicorn | Fixed stack. The `binary` psycopg wheel avoids needing libpq in the image. |
| pytest, pytest-django, ruff | Fixed stack (dev only). |

No other libraries are used.

## Project layout
- `core`: app clock, error shape, role permissions, email helper, job runner, test hooks, healthz.
- `accounts`: users, API tokens, one-time link tokens, auth API.
- `studio`: classes. `billing`: packs, checkouts, FakePay, webhook, credit ledger.
  `bookings`: book/cancel and class cancellation with refunds.
- `web`: server-rendered Vietnamese pages (Django templates, session login).
- Each domain app keeps business rules in `services.py`; API views and web views both call them,
  so the UI and the API can never disagree.

## Accounts and auth
- Custom user model with `email` as the login. Emails are stored lowercased and are also
  protected by a unique index on `lower(email)`.
- API tokens are random 32-byte URL-safe strings; only their SHA-256 is stored. A user may hold
  several tokens (several devices). Tokens do not expire; logout deletes the token that was used.
- Password rule is only "at least 10 characters" (as specified); Django's other validators are off.
- Password reset and instructor invite use the same single-use token table with different
  lifetimes (60 minutes / 72 hours). Unknown, used and expired tokens all give 400 INVALID_TOKEN.
  Both links go to `/reset-password?token=...`.
- `POST /api/auth/logout` returns 200 `{"status":"ok"}`; password reset confirm returns 200
  `{"status":"ok"}`.
- The web UI uses Django session login (with CSRF protection) instead of bearer tokens.
- The admin is created by a data migration (`accounts/0002_seed_admin`) from ADMIN_EMAIL /
  ADMIN_PASSWORD if no user with that email exists; `/__test/reset` re-uses the same function.
  An existing admin's password is never overwritten.

## API conventions
- Error messages are in Vietnamese (the UI shows them directly). DRF validation messages are
  localized through `LANGUAGE_CODE = "vi"`.
- Malformed JSON gives 400 INVALID_JSON; non-JSON bodies give 415 UNSUPPORTED_MEDIA_TYPE;
  missing or invalid bearer token gives 401 UNAUTHENTICATED.
- Unknown paths under /api, /__test and /healthz return the JSON error shape; other unknown
  paths return an HTML 404 page.

## Clock and test hooks
- `/__test/clock` freezes the app time at the given instant (it does not tick forward). It is
  stored in a single-row table and only consulted when TEST_HOOKS=1.
- `/__test/reset` truncates every table (Django `flush`), which also clears a clock override,
  then re-creates the admin.

## Email
- Emails are sent synchronously over SMTP right after the business transaction commits. A mail
  failure is logged and does not undo the action.
- Every email is plain text (`emails/<kind>.txt`) plus an HTML alternative: the same text
  wrapped in one shared layout (`templates/emails/layout.html`), so the two never drift apart.

## Background jobs
- `python manage.py run_worker` calls `core.jobs.run_due_jobs()` every 30 s
  (`WORKER_INTERVAL_SECONDS`), refreshing DB connections between runs and stopping cleanly on
  SIGTERM. A failing job is logged and does not stop the others. `--once` runs a single pass.
- Jobs: `billing.services.expire_checkouts`, `bookings.jobs.send_reminders`,
  `bookings.jobs.close_started_waitlists`, `bookings.jobs.expire_waitlist_offers`,
  `bookings.jobs.mark_unmarked_attended` and `bookings.jobs.send_suspension_emails`.
  All are idempotent, so the worker and `/__test/jobs/run` may overlap safely.
  `ran` in the jobs/run response counts the jobs that did work.
- Reminders go to booked members of scheduled classes starting within 24 h ± 5 min of now.
  Each booking is claimed with a conditional UPDATE of `reminder_sent_at` before sending, so it
  is reminded at most once; if SMTP fails the claim is released and the next run retries.
  With a 30 s interval every booking passes through the 10-minute window many times.

## Web UI
- Pages call the same services as the API; errors become `toast-error` with the same
  Vietnamese message, successes `toast-success` (post/redirect/get with Django messages).
- `/` redirects signed-in users to their page (member `/classes`, admin `/admin`, instructor
  `/instructor`). Role pages redirect anonymous users to `/login?next=...`.
- `/classes?start=YYYY-MM-DD` shows 7 days from `start` (default today); prev/next move by 7.
  `btn-book` stays clickable for full classes so the server answers with the error toast; it
  is disabled only for cancelled or started classes.
- `/admin` takes `startsAt` from a `datetime-local` input, read in STUDIO_TIMEZONE. It also
  creates/toggles packs, invites instructors and deletes classes without bookings.
- No JavaScript is required; the only script fades toasts out. No confirm() dialogs.

## Classes
- `startsAt` without an offset is accepted and read in STUDIO_TIMEZONE. Classes in the past may be
  created (useful for back-filling the schedule).
- "A class with bookings" means active (non-cancelled) bookings. Deleting a class removes its
  cancelled booking rows; the ledger keeps its own `ref` strings, so credit history survives.
- A class can only be cancelled before it starts (409 CLASS_STARTED); cancelling twice gives
  409 CLASS_CANCELLED, as does PATCHing a cancelled class. Capacity cannot be lowered below the
  number of active bookings (422 on `capacity`).
- Cancelled classes report `spotsLeft: 0`. Listing ranges are limited to 62 days (422).
- `GET /api/instructor/classes` returns the instructor's classes that have not ended yet,
  including cancelled ones (with their status). The roster lists active bookings only.
- Extra read endpoint: `GET /api/classes/{id}`.

## Credits and FakePay
- Each member has a `CreditAccount` row holding the balance (with a `balance >= 0` check
  constraint) next to the append-only `LedgerEntry` table. Every change locks the account row,
  writes the ledger entry and updates the balance in one transaction.
- Ledger reasons: `purchase`, `booking`, `booking_refund`, `class_cancelled_refund`; `ref` is
  `checkout:<uuid>` or `booking:<id>`.
- Checkout ids are UUIDs. A checkout stores the pack's credits and price at the time it was
  started, and the webhook amount is compared with that price. Inactive packs cannot be bought
  (404).
- The FakePay page always shows both buttons. Pressing one makes the app's server POST a signed
  webhook to `FAKEPAY_WEBHOOK_URL` (default `http://127.0.0.1:8080/api/payments/webhook`, i.e.
  over HTTP to itself, like an external provider would); gunicorn runs several workers and
  threads so this cannot deadlock.
- Webhook handling: bad/missing signature -> 401 INVALID_SIGNATURE (nothing stored). Malformed
  JSON -> 400, missing fields -> 422. Every authentic event is stored with its outcome;
  a repeated `eventId` -> 200 `{"status":"duplicate"}`. Unknown checkout, amount mismatch,
  already completed or expired checkouts -> 200 with nothing granted, and a warning is logged.
  A checkout whose 30 minutes are over is treated as expired even if the expiry job has not run.
  A failed event marks the checkout failed; a new checkout is needed to retry.

## Bookings
- Concurrency: booking and cancelling lock the class row (`SELECT ... FOR UPDATE`) first, then
  the member's user row with `FOR NO KEY UPDATE`, then the member's credit account row. The
  no-key user lock still serializes booking/no-show penalty operations but lets foreign-key
  checks from payment transactions proceed, avoiding user/credit-account deadlocks. Class
  cancellation locks the class, then users and accounts in user-id order. This fixed order
  rules out deadlocks; a partial unique index also guarantees one active booking per member
  and class.
- Check order when booking: cancelled, started, already booked, full, then credits.
- Cancelling an already cancelled booking -> 409 ALREADY_CANCELLED. A member may re-book after
  cancelling. `GET /api/me/bookings` is sorted by class start, newest first.
- `/api/me/credits` and `/api/me/bookings` are member endpoints (403 for other roles).

## Waitlist (F1)
- Entries are `waiting`, `promoted`, `left` or `closed`; the line is ordered by entry id.
  Position is 1-based among waiting entries. `/api/me/waitlist` and the admin/instructor lists
  show waiting entries only.
- Join checks in order: cancelled, started, already booked, already waitlisted, then not full.
  Credits are not checked or taken when joining.
- Leaving a waiting entry gives 200; leaving any other state gives 409 NOT_WAITLISTED. Leaving
  an ordinary waiting entry never triggers promotion. Leaving while holding an outstanding
  offer releases that held spot and passes it on immediately.
- Promotion runs inside the freeing transaction under the class row lock. Before checking
  suspension or touching any balance it locks the waiting members' user rows in ascending
  user-id order (the same mutex used by no-show penalties), then their credit accounts in the
  same order, preserving the global lock order and avoiding cross-class deadlocks.
- Members without enough credits keep their place and are skipped. They receive at most one
  insufficient-credit email per member per class, tracked by `credit_notice_sent_at`; the
  suppression survives leaving and rejoining. Started or cancelled classes are never promoted.
- Buying credits does not trigger promotion. A spot left open can be booked directly by anyone,
  except while a waitlist offer is holding it; `spotsLeft` subtracts outstanding offers even
  after their deadline until the expiry job rotates them. A successful direct booking closes
  that member's waiting entry. Cancelling a class closes waiting entries without a waitlist
  email.
- The class-start closing job claims and releases entries exactly like booking reminders, so an
  SMTP failure is retried and a worker overlap cannot send twice.
- `btn-join-waitlist` stays clickable when already waiting (the server answers with the error
  toast) and is hidden when the member is booked.
- Promotion re-reads the clock after taking the account locks; the closing job re-checks each
  entry under the class row lock so a postponed class keeps its line.
- The insufficient-credit notice is marked inside the freeing transaction so concurrent freeings
  cannot duplicate it; if sending fails the marker is cleared, so the next freeing retries it.
- At exactly 2 hours before start the offer flow is used; auto-booking applies only when the
  spot frees more than 2 hours before start. An active offer is represented directly on the
  waiting entry and expires exactly at `offeredAt + 30 minutes` (acceptance is active before
  the deadline; the deadline instant itself is expired). The offer email includes `/me`, where the member can press
  the accept action, and documents the authenticated API endpoint. Accepting is treated as a
  booking action and returns 200 with the booking representation. The normal rule against
  booking a started class still applies when the 30-minute window extends past the start time.
- The expiry job closes an unanswered entry before looking for the next member. Rotation of an
  existing offer (by expiry or by the holder leaving) always makes another offer, even if the
  class was postponed beyond the 2-hour cutoff; the time-based offer/auto-book choice applies
  only to newly freed spots. As with leaving, that member may join the same line again later,
  but only at the back.

## Cancellation, attendance and no-shows (F2)
- The 24-hour and 2-hour refund boundaries are inclusive: exactly 24 hours before start is a
  full refund; exactly 2 hours before start is a 50% refund rounded down. Anything under 2
  hours refunds zero. Any partial or zero-refund member cancellation uses status
  `late_cancelled`; only a full-refund member cancellation uses `cancelled`. The refund amount
  is stored on the booking, and pre-F2 cancelled bookings are backfilled as fully refunded
  because all pre-F2 cancellations were. The web confirmation carries the previewed amount as
  an expectation checked inside the cancellation transaction; a lower authoritative refund
  leaves the booking unchanged and redisplays the updated amount for reconfirmation. Direct API
  cancellation does not use that expectation.
- `attended` and `no_show` are terminal attendance states; once marked they cannot be changed.
  They still count as occupied spots (a booking is not a cancellation), so capacity cannot be
  re-sold in the pre-start part of the attendance window.
- The attendance window includes its opening instant and excludes `endsAt + 24h`; at that instant
  the automatic-attendance job owns the booking instead. Automatic marks have no marking user.
- A no-show is counted at the time it was marked, using an inclusive 30-day lookback. The member
  mutex is taken before the marking clock is read and is held through penalty calculation, so
  reverse-scheduled concurrent marks cannot both miss the third strike. An active suspension is
  not extended by further no-shows. After it expires or is lifted, a later no-show can start a
  new suspension if the rolling count again reaches three.
- `suspendedUntil` is a direct field of the JSON error object, alongside `code` and `message`.
- Suspension mail is claimed before sending (like reminder and waitlist mail), so concurrent workers
  cannot send it twice; if SMTP fails the marker is cleared and the job retries.
- Suspended members may join a waitlist, but promotion and offers skip them while the suspension
  is active. If a studio cancellation converts a pre-start no-show back into a cancelled booking,
  the member's active suspension is recalculated under the same member lock: it is removed when
  fewer than three no-shows in its original 30-day lookback remain; otherwise its original start
  and end are preserved.
  `DELETE /api/admin/members/{id}/suspension` returns `{"status":"ok"}`; unknown members and
  members without a suspension row return 404.
