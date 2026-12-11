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

Copy `.env.example` to `.env` to override settings (DB URL, CORS origins, upload dir, ...).

## Tests

```bash
docker compose up -d db
docker exec <db-container> psql -U postgres -c "create database pilot_ops_test"   # once
pytest
```

Tests run against a real Postgres database (`pilot_ops_test`); the schema is created from the models.

## Layout

```
app/main.py            app factory, CORS, error handlers
app/core/              settings, DB session, ids, error type
app/api/deps.py        current user (auth seam), list params, pagination helper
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
- **Auth is stubbed.** `get_current_user` in `app/api/deps.py` returns a fixed user (`STUB_USER_*`).
  Every router depends on it, so JWT later means changing that one function. Columns that record
  "who did it" (document uploader, comment author, assignment `assignedBy`) store the user id without a
  foreign key to employees, because the stub user has no employee row.
- Files are stored on disk under `UPLOAD_DIR` and served through authenticated routes
  (`/employees/{id}/documents/{docId}`, `/files/{name}`), never as a public static mount.
- Reference data seeded by migrations: SLA hours per priority (`sla_policies`: High 4h, Medium 8h,
  Low 24h). Edit the table to change them. No demo data is loaded.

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
