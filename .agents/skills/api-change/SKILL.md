---
name: api-change
description: "Required whenever a session adds or changes an API endpoint in this repository. Use it to apply list pagination, document the endpoint, and test authorization."
---

# API change checklist

Follow this checklist for every API endpoint you add or change. API routes are mounted under `/api/` in `config/urls.py`; look in the owning app's `urls.py` and `views.py` (`accounts`, `billing`, `bookings`, or `studio`).

- [ ] **Paginate list endpoints.** Accept `?limit=` (default `20`, maximum `100`) and `?cursor=`. Omit the cursor to request the first page. Return `{"items": [...], "nextCursor": "<opaque>"}`, with `nextCursor` set to JSON `null` when there is no next page. Clients pass the opaque value back as `cursor`.
- [ ] **Document each new or changed endpoint.** Update `docs/api.md` (create it if it does not exist). Include the HTTP method and path, one request example, and one response example with its status and body, if any.
- [ ] **Test authorization for every role.** For each new or changed method and path, cover `admin`, `instructor`, and `member` (defined in `accounts/models.py`). Assert the expected success status for allowed roles and HTTP `403` for forbidden roles. Add pytest cases in the owning app's `tests/test_*.py` using the `auth(role)` fixture from `conftest.py`. Run `pytest` with the test PostgreSQL database available.
