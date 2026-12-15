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
  the member's credit account row. Class cancellation locks the class, then accounts in user-id
  order. This fixed order rules out deadlocks; a partial unique index also guarantees one active
  booking per member and class.
- Check order when booking: cancelled, started, already booked, full, then credits.
- Cancelling an already cancelled booking -> 409 ALREADY_CANCELLED. A member may re-book after
  cancelling. `GET /api/me/bookings` is sorted by class start, newest first.
- `/api/me/credits` and `/api/me/bookings` are member endpoints (403 for other roles).
