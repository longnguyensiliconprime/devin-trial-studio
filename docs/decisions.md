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
