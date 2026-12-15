# Studio Booking

Booking app for a small fitness/yoga studio: members buy credit packs and book classes,
instructors see their rosters, the admin runs the schedule. UI in Vietnamese.
Specifications: [v1](docs/spec/v1.md), [F1](docs/spec/f1-waitlist.md), [F2](docs/spec/f2-policy.md). Decisions: [docs/decisions.md](docs/decisions.md).

## Run

```sh
docker compose up --build
```

- App (web UI + JSON API under `/api`): http://localhost:8080 — pages `/classes`, `/me`
  (member), `/admin`, `/instructor`, `/register`, `/login`
- Worker: the `worker` service runs `python manage.py run_worker` (jobs every 30 s)
- Mailpit (all outgoing email): http://localhost:8025
- Admin login: `admin@studio.local` / `admin-password-123` (override with `ADMIN_EMAIL`,
  `ADMIN_PASSWORD`).

Configuration is by environment variables with defaults in `docker-compose.yml`
(`ADMIN_EMAIL`, `ADMIN_PASSWORD`, `STUDIO_TIMEZONE`, `SMTP_HOST`, `SMTP_PORT`, `FAKEPAY_SECRET`,
`APP_BASE_URL`, `TEST_HOOKS`). Start with `TEST_HOOKS=1 docker compose up --build` to enable the
`/__test/*` endpoints. Data is kept in the `pgdata` named volume; migrations run on start.

## Test

Needs Python 3.12 and a PostgreSQL 16 reachable with the `POSTGRES_*` variables
(defaults: `localhost:5432`, database/user/password `studio`):

```sh
docker run -d --name studio-pg -p 5432:5432 -e POSTGRES_USER=studio \
  -e POSTGRES_PASSWORD=studio -e POSTGRES_DB=studio postgres:16
pip install -r requirements-dev.txt
ruff check . && pytest
```

CI (`.github/workflows/ci.yml`, job `ci`) runs the same on every pull request.

## Architecture

```
browser ──HTML forms──▶ web (Django templates, session auth) ─┐
API client ──JSON────▶ /api (DRF views, bearer tokens) ───────┼─▶ services.py ─▶ PostgreSQL 16
                                                              │        │
                                                              │        └─▶ SMTP ─▶ Mailpit
```

- One Django project (`config`) with apps: `core` (clock, errors, permissions, email, jobs,
  test hooks), `accounts` (users, tokens, auth), `studio` (classes), `billing` (packs,
  checkouts, FakePay, signed webhook, credit ledger), `bookings` (book/cancel, refunds).
- Credits are only granted by the HMAC-signed FakePay webhook (`/fakepay/{id}` is a fake
  provider page that posts it). Capacity and balances are protected by row locks taken in a
  fixed order (class, then user, then credit account).
- Business rules live in each app's `services.py`; API views and web views are thin wrappers
  around them.
- Time always comes from `core.clock.now()`, which honours the `/__test/clock` override.
- Background jobs are plain functions listed in `settings.BACKGROUND_JOBS` (checkout expiry,
  24 h class reminders, waitlist closing when classes start, waitlist-offer expiry, automatic attendance, suspension mail). The `worker` service runs them
  every 30 s with `python manage.py run_worker`; `/__test/jobs/run` runs them synchronously.
