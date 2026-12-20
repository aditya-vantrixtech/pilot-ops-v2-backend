# Ops Pilot v2 backend

FastAPI + PostgreSQL (SQLAlchemy 2.0 async, Alembic) API for the Ops Pilot frontend.
Contract: `pilot-ops-v2/docs/ops-pilot-api-requirements.pdf` (base path `/api/v1`).

## Run locally

```bash
python -m venv .venv && .venv/Scripts/activate      # Windows; use bin/activate elsewhere
pip install -e ".[dev]"
docker compose up -d db                              # Postgres on host port 5433
alembic upgrade head
uvicorn app.main:app --reload                        # http://localhost:8000/docs
```

Everything in Docker: `docker compose up --build` (runs migrations, then the API on :8000).

Postgres is published on **5433**, not 5432, so it does not collide with a locally installed
Postgres. Connect with `postgresql://postgres:postgres@localhost:5433/pilot_ops`.

Copy `.env.example` to `.env` to override settings (DB URL, CORS origins, JWT secret, upload dir, ...).
Local login: `superadmin` / `admin123` (you must change it on first login).

## Tests

```bash
docker compose up -d db
docker exec <db-container> psql -U postgres -c "create database pilot_ops_test"   # once
pytest
```

Tests run against a real Postgres database (`pilot_ops_test`); the schema is created from the models.

## Demo data

```bash
alembic upgrade head
python scripts/seed_demo.py     # development only; safe to re-run (does nothing if already loaded)
```

Loads 3 departments, 4 teams, 8 employees, 10 skills, 4 roles with 5 users, 8 assets, 6 tickets,
2 clients, 4 jobs, 5 candidates, 4 interviews and 1 offer. Demo logins (password `Demo@1234`):
`hr.manager`, `recruiter`, `it.support`, `engineer`, `viewer` (the last two are read-only).
It also loads the newer features, each part skipped when already present (so it works on a database
seeded earlier): a published holiday calendar for the current financial year plus a draft copy for the
next, a released half-yearly appraisal cycle and an open quarterly one (with goals and appraisals in
every stage), and employee self-service data: the employee Aditya H (login `aditya.h`,
`aditya.h@candentech.com`, role Employee) with shared and unshared documents, tickets and an emergency
contact, plus a login for every other employee (random one-time passwords, not printed).
The script refuses to run unless `ENV=development` and never deletes data.

## Layout

```
app/main.py            app factory, CORS, error handlers
app/core/              settings, DB session, ids, error type
app/api/deps.py        auth + permission dependencies, list params, pagination helper
app/api/v1/            one router per resource
app/models/            SQLAlchemy models        app/schemas/   Pydantic (camelCase on the wire)
app/services/          SLA rules, skill matching
app/storage/           local-disk file storage (swap for S3/Blob later)
alembic/versions/      migrations (one per phase)
```

## Conventions

- Lists return `{data, meta: {page, pageSize, total}}` and take `page`, `pageSize`, `sort` (`-field`
  for descending, text sorts are case-insensitive) and `search`.
- Errors are `{error: {code, message, fields?}}`; unknown references on create/update are 422 with the
  offending request field, deleting something still referenced is 409.
- Ids are server generated and globally unique (`emp_…`, `ast_…`, `TKT-1001`, ...).
- **Auth is JWT, delivered as cookies (or bearer).** `POST /auth/login` sets an HttpOnly access
  cookie (15 min, `JWT_EXPIRE_MINUTES`), an HttpOnly rotating refresh cookie (path `/api/v1/auth`,
  `REFRESH_TOKEN_DAYS`, stored hashed in `refresh_tokens`) and a `csrf_token` cookie; the body still
  returns `accessToken` + `csrfToken`. Cookie-authenticated POST/PUT/PATCH/DELETE (and `/auth/refresh`)
  must send `X-CSRF-Token`; `Authorization: Bearer` requests skip CSRF. `POST /auth/refresh` rotates the
  session (call it on 401 / page load); reusing a rotated refresh token revokes its whole family.
  Logout, password change/reset and disabling a user revoke refresh tokens. Browser frontend must use
  `credentials: "include"`; set `COOKIE_DOMAIN` if it needs to read cookies across subdomains.
  Every router depends on `get_current_user` (401 without a valid token; 403 `password_change_required`
  while `mustChangePassword` is set, except `/me`, `/auth/change-password`, `/auth/logout`).
  Permissions are `<module>:<action>` (catalog in `app/core/permissions.py`, `GET /permissions`).
  Resource routers are guarded in `app/api/v1/__init__.py` by `require_module(...)` (HTTP method ->
  action: GET view, POST create, PUT/PATCH edit, DELETE delete); exports/imports and the Users & Access
  routes declare their own `require_permission(...)`. Columns that record "who did it" store the user id
  (`usr_...`) without a foreign key, so history survives user deletion.
- **Seed.** Migration `a3c9d1e57b20` and app startup both idempotently create the system role
  "Super Admin" (always the full catalog) and user `superadmin` (password `SUPERADMIN_INITIAL_PASSWORD`,
  default `admin123` for local dev only, `mustChangePassword=true`). An existing user is never modified.
  With `ENV` other than `development`: startup refuses the default `JWT_SECRET`, seeding refuses the
  default password, and a warning is logged while `superadmin` still has `mustChangePassword=true`.
- Security events (login success/failure/lockout, password changes/resets, user and role changes) are
  logged on the `audit` logger. Login lockout is in-process (per username, `LOGIN_MAX_FAILURES` /
  `LOGIN_LOCKOUT_MINUTES`); with several workers the limit applies per worker.
- Files are stored on disk under `UPLOAD_DIR` and served through authenticated routes
  (`/employees/{id}/documents/{docId}`, `/files/{name}`), never as a public static mount.
- Reference data seeded by migrations: SLA hours per priority (`sla_policies`: High 4h, Medium 8h,
  Low 24h). Edit the table to change them. No demo data is loaded.

- **Holiday calendar** (`app/api/v1/holidays.py`): one calendar per financial year (1 Apr - 31 Mar,
  identified by its start year), holidays embedded in `GET /holiday-calendars`. Reads need only a login
  (drafts are listed only to `holidays:update`); writes need `holidays:create|update|delete`, declared per
  route because this module has no `view`/`edit`. Copying a calendar moves 29 Feb to 28 Feb in non-leap years
  (1 Mar if 28 Feb is taken). Migration `f3b8c6d2a419` also adds the three keys to any role named
  "HR Manager" / "HR".

- **Appraisals, phase 1-2** (`app/api/v1/appraisal_cycles.py`, `goals.py`): HR manages cycles
  (`draft -> open -> closed -> released`; launch snapshots one appraisal per eligible employee with their
  manager and department) under `appraisals:view|create|edit|delete`. Goals/KPIs are scoped by relationship:
  an employee sees their own, a manager their direct reports' (`employees.manager_id`), HR everything;
  anything else is 404. Self-created goals start `proposed` and need a manager/HR approval (never your own).
  `CurrentUser.employee_id` (from `users.employee_id`) is internal and not part of `/me`. Migration
  `a4d9e1c7b520` also adds the four keys to any role named "HR Manager" / "HR".
- **Appraisals, phase 3-5** (`app/api/v1/appraisals.py`, `app/services/ratings.py`): launch snapshots the
  employee's approved goals in the cycle as scoreable items (a general "Overall performance" item if none).
  Flow: employee `PUT .../self` + `POST .../self/submit` (before `selfDue`), manager `PUT .../manager` +
  `POST .../manager/submit` (before `managerDue`; HR may act on their behalf or waive the self-assessment),
  HR `POST .../finalize`; `POST .../reopen` steps back one stage. Overall rating = weighted average of the
  manager's 1-5 scores, rounded half-up to one decimal (equal weights if all are 0), or the manager's
  `overrideRating` (reason required); label follows the rounded rating. Employees see the manager's scores
  and the rating only for a *finalized* appraisal in a *released* cycle. `POST /appraisal-cycles/{id}/release`
  needs every appraisal finalized unless `force=true`. Responses carry `actions` (what the caller may do).

- **Employee self-service portal** (`app/api/v1/me.py`, `directory.py`): `/me/profile`, `/me/emergency-contacts`,
  `/me/documents`, `/me/tickets`, `/me/summary`, plus `/directory` and `/celebrations` for every logged-in user.
  No module permission is involved: every query is filtered by the caller's linked employee
  (`/me` returns `employeeId`), and other people's records are 404. The seeded system role "Employee"
  (`role_employee`, no permissions) is for ordinary staff. The self-service profile never contains salary,
  probation, on/offboarding or permission data and only lets contact details change. HR decides which documents
  an employee sees with `sharedWithEmployee` (`PATCH /employees/{id}/documents/{docId}`; default false);
  employees can add ID/address proof and certificates themselves. `POST /users/provision` (`users:create`)
  bulk-creates logins for employees without one: one-time passwords are returned once (JSON or `?format=csv`,
  `Cache-Control: no-store`) and must be changed at first login. Migration `c6f3a9b4d752`.
  Known gap, not part of this work: `/files/{name}` serves any stored file to holders of `documents`,
  `recruitment` or `helpdesk` permissions without checking ownership.

## Frontend changes this contract implies (spec section 8)

- Employees use `birthday` (not `dateOfBirth`).
- Interviews send `scheduledAt`; drop the `date` / `time` reads.
- Offers use status `Draft` (not `Pending`) and `offeredCTC` as a number plus `currency`.
- Names that used to be strings (job client/department, interviewer, approver, recruiter, uploader,
  comment author, asset assignee) are now `…Id` plus an embedded `{id, name}` ref.
- Replace `lib/matching/*` with `GET /jobs/{jobId}/matches`.

## Behaviour beyond the spec

- Added: create/update/delete for departments and teams; `POST` for onboarding tasks and offboarding
  steps; `GET`/`DELETE` for interviews; `GET` for a single offer; `GET` lists for employee and
  candidate documents.
- Onboarding tasks and offboarding steps can be fully edited (`PATCH`, any field) and deleted (`DELETE`).
- `POST /jobs/{id}/publish` opens a Closed / On Hold job (409 if already Open; 422 if `closingDate` has passed).
- CSV export: `GET /{employees,assets,candidates,jobs,tickets,skills,clients}/export`, same filters as the list.
  CSV import: `POST /{employees,assets,skills,clients}/import` (`?dryRun=true` to validate). Import uses names,
  not ids (department, team, manager, skills, assigned-to), validates every row first and is all-or-nothing;
  the response lists every problem with its spreadsheet row number. Headers match the export, so an exported
  file can be edited and re-imported. Cells starting with `= + - @` are prefixed with `'` on export (CSV
  injection guard) and unprefixed on import.
- `PUT /employees/{id}/permissions` upserts (unknown id + `name` creates).
- Asset status and assignee stay consistent (assigned <=> status `Assigned`); one open assignment per asset.
- Offers: only a Released offer can be accepted/rejected/expired; terms are editable only in Draft.
- Talent matches exclude Rejected/Joined candidates and people with no matching skill; a job with no
  skills has no matches (0%).

## API reference for the frontend

`docs/API.md` lists every endpoint with query params, request/response types and conventions;
`docs/openapi.json` is the machine-readable schema (e.g. `npx openapi-typescript docs/openapi.json -o api.d.ts`).
Regenerate both after changing any endpoint or schema: `python scripts/gen_api_docs.py`.
