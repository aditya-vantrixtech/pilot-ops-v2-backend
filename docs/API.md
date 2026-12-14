# Ops Pilot API reference

Generated from the running app (`python scripts/gen_api_docs.py`). Source of truth for the contract is the
OpenAPI schema: live at `/openapi.json` and `/docs`, and saved as `docs/openapi.json` (feed it to `openapi-typescript` to generate FE types).

**138 endpoints.** Base URL `http://localhost:8000/api/v1` (except `/health`).

## Conventions

- **JSON, camelCase.** Ids are strings. Dates are `YYYY-MM-DD`; datetimes are ISO 8601 UTC (`2026-12-11T10:40:53Z`).
- **Auth:** none yet. `GET /me` returns a fixed user. When JWT is added, requests will carry
  `Authorization: Bearer <token>`.
- **Refs:** responses embed `{ id, name }` next to every foreign key (`departmentId` + `department`).
  Requests send only the `…Id` (and `skillIds`); never send embedded refs or `id`.
- **Lists:** `GET` collections return `{ data: T[], meta: { page, pageSize, total } }` and accept
  `page` (default 1), `pageSize` (default 20, max 200), `sort` (field name, `-field` for descending, e.g.
  `-createdAt`, `joinDate`; default `-createdAt`) and `search` (case-insensitive substring over the resource's
  text fields). Other query params are filters, listed per endpoint.
  Exceptions that return a plain array: nested child lists (emergency contacts, employment history,
  employee/candidate documents, candidate notes), `GET /employees/birthdays`, `GET /jobs/{id}/pipeline`,
  and the dashboard endpoints.
- **Errors:** `{ "error": { "code": string, "message": string, "fields"?: { "<field>": "<message>" } } }`.
  - `404 not_found` unknown id · `422 validation_error` bad body/query, or an unknown referenced id
    (`fields` names the request field, e.g. `departmentId`) · `409 conflict` duplicate unique value, or deleting
    something that is still referenced · `413` upload over 25 MB.
- **Files:** upload with `multipart/form-data`; responses carry `url` (use it as-is, it is served by the API).
- **Deleting:** `DELETE` returns `204`. Employees are soft-deleted (status becomes `inactive`).
- **Server-set fields:** `id`, `createdAt`, `updatedAt`, ticket `status` (starts `Open`), `dueAt`, `slaStatus`,
  offer `status` (starts `Draft`), and all counts (`applicantCount`, `jobCount`, `candidateCount`).
- **CORS:** allowed origins come from the `CORS_ORIGINS` env var (default `http://localhost:3000`).

```ts
type Ref = { id: string; name: string };
type Page<T> = { data: T[]; meta: { page: number; pageSize: number; total: number } };
```

## Endpoints

### Auth

#### `POST /auth/login`

- **Body** (JSON): `LoginInput`
- **Response**: `200` `Token`

#### `POST /auth/refresh`

Cookie session renewal (also restores a session after a page reload). Rotates the refresh token; send `X-Requested-With: XMLHttpRequest` (no CSRF token needed, so reload works).

- **Response**: `200` `Token`

#### `POST /auth/change-password`

Authenticated (allowed while a password change is forced). Returns a fresh session: tokens and refresh cookies issued before the change stop working.

- **Body** (JSON): `ChangePasswordInput`
- **Response**: `200` `Token`

#### `POST /auth/logout`

Revokes the refresh-token family and clears the session cookies. A bearer-only client just discards its access token (it expires within minutes).

- **Response**: `204` No Content

### Meta & permission catalog

#### `GET /health`

- **Response**: `200` JSON

#### `GET /me`

Allowed while a password change is pending (so the UI can read `mustChangePassword`).

- **Response**: `200` `CurrentUser`

#### `GET /permissions`

Permission catalog grouped by module, for the role matrix.

- **Response**: `200` `PermissionGroup[]`

### Users

#### `GET /users`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `roleId`?: string
- **Query** `status`?: string
- **Response**: `200` `Page<User>`

#### `POST /users`

- **Body** (JSON): `UserInput`
- **Response**: `201` `User`

#### `GET /users/{userId}`

- **Response**: `200` `User`

#### `PATCH /users/{userId}`

- **Body** (JSON): `UserPatch`
- **Response**: `200` `User`

#### `DELETE /users/{userId}`

- **Response**: `204` No Content

#### `POST /users/{userId}/reset-password`

Admin reset: sets mustChangePassword=true and invalidates the user's existing tokens.

- **Body** (JSON): `ResetPasswordInput`
- **Response**: `204` No Content

### Roles

#### `GET /roles`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<Role>`

#### `POST /roles`

- **Body** (JSON): `RoleInput`
- **Response**: `201` `Role`

#### `GET /roles/{roleId}`

- **Response**: `200` `Role`

#### `PATCH /roles/{roleId}`

- **Body** (JSON): `RolePatch`
- **Response**: `200` `Role`

#### `DELETE /roles/{roleId}`

- **Response**: `204` No Content

### Departments & teams

#### `GET /departments`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<Department>`

#### `POST /departments`

- **Body** (JSON): `DepartmentInput`
- **Response**: `201` `Department`

#### `GET /departments/{departmentId}`

- **Response**: `200` `Department`

#### `PATCH /departments/{departmentId}`

- **Body** (JSON): `DepartmentPatch`
- **Response**: `200` `Department`

#### `DELETE /departments/{departmentId}`

- **Response**: `204` No Content

#### `GET /teams`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `departmentId`?: string
- **Response**: `200` `Page<Team>`

#### `POST /teams`

- **Body** (JSON): `TeamInput`
- **Response**: `201` `Team`

#### `GET /teams/{teamId}`

- **Response**: `200` `Team`

#### `PATCH /teams/{teamId}`

- **Body** (JSON): `TeamPatch`
- **Response**: `200` `Team`

#### `DELETE /teams/{teamId}`

- **Response**: `204` No Content

### Employees

#### `GET /employees`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `departmentId`?: string
- **Query** `teamId`?: string
- **Query** `managerId`?: string
- **Query** `status`?: string
- **Response**: `200` `Page<Employee>`

#### `POST /employees`

- **Body** (JSON): `EmployeeInput`
- **Response**: `201` `Employee`

#### `GET /employees/birthdays`

- **Query** `days`?: number (>= 1, <= 366, default 30)
- **Response**: `200` `Birthday[]`

#### `GET /employees/{employeeId}`

- **Response**: `200` `Employee`

#### `PATCH /employees/{employeeId}`

- **Body** (JSON): `EmployeePatch`
- **Response**: `200` `Employee`

#### `DELETE /employees/{employeeId}`

Soft delete: the employee is kept (documents, history, references) and set inactive.

- **Response**: `204` No Content

#### `GET /employees/{employeeId}/emergency-contacts`

- **Response**: `200` `EmergencyContact[]`

#### `POST /employees/{employeeId}/emergency-contacts`

- **Body** (JSON): `EmergencyContactInput`
- **Response**: `201` `EmergencyContact`

#### `PATCH /employees/{employeeId}/emergency-contacts/{contactId}`

- **Body** (JSON): `EmergencyContactPatch`
- **Response**: `200` `EmergencyContact`

#### `DELETE /employees/{employeeId}/emergency-contacts/{contactId}`

- **Response**: `204` No Content

#### `GET /employees/{employeeId}/employment-history`

- **Response**: `200` `EmploymentHistory[]`

#### `POST /employees/{employeeId}/employment-history`

- **Body** (JSON): `EmploymentHistoryInput`
- **Response**: `201` `EmploymentHistory`

#### `PATCH /employees/{employeeId}/employment-history/{recordId}`

- **Body** (JSON): `EmploymentHistoryPatch`
- **Response**: `200` `EmploymentHistory`

#### `DELETE /employees/{employeeId}/employment-history/{recordId}`

- **Response**: `204` No Content

#### `POST /employees/{employeeId}/onboarding-tasks`

- **Body** (JSON): `OnboardingTaskInput`
- **Response**: `201` `OnboardingTask`

#### `PATCH /employees/{employeeId}/onboarding-tasks/{taskId}`

- **Body** (JSON): `OnboardingTaskPatch`
- **Response**: `200` `OnboardingTask`

#### `DELETE /employees/{employeeId}/onboarding-tasks/{taskId}`

- **Response**: `204` No Content

#### `POST /employees/{employeeId}/offboarding-steps`

- **Body** (JSON): `OffboardingStepInput`
- **Response**: `201` `OffboardingStep`

#### `PATCH /employees/{employeeId}/offboarding-steps/{stepId}`

- **Body** (JSON): `OffboardingStepPatch`
- **Response**: `200` `OffboardingStep`

#### `DELETE /employees/{employeeId}/offboarding-steps/{stepId}`

- **Response**: `204` No Content

#### `PUT /employees/{employeeId}/permissions`

Upsert. Known id -> update `granted` (and `name` if sent); otherwise create (needs `name`).

- **Body** (JSON): `PermissionItemInput[]`
- **Response**: `200` `Permission[]`

#### `PUT /employees/{employeeId}/probation`

- **Body** (JSON): `ProbationInput`
- **Response**: `200` `Probation`

### Employee documents

#### `POST /employees/{employeeId}/documents`

- **Body** (multipart/form-data): `file`: File, `type`: string, `name?`: string | null
- **Response**: `201` `EmployeeDocument`

#### `GET /employees/{employeeId}/documents`

- **Response**: `200` `EmployeeDocument[]`

#### `GET /employees/{employeeId}/documents/{docId}`

- **Response**: `200` file download (binary)

#### `DELETE /employees/{employeeId}/documents/{docId}`

- **Response**: `204` No Content

#### `GET /documents/types`

- **Response**: `200` `string[]`

#### `GET /documents`

Documents grouped by employee (inactive employees excluded).

- **Query** `search`?: string
- **Query** `type`?: string
- **Query** `departmentId`?: string
- **Query** `coverage`?: string (pattern ^(has|missing)$)
- **Response**: `200` `DocumentsResponse`

### Assets

#### `GET /assets`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `category`?: string
- **Query** `status`?: string
- **Query** `assignedToId`?: string
- **Response**: `200` `Page<Asset>`

#### `POST /assets`

- **Body** (JSON): `AssetInput`
- **Response**: `201` `Asset`

#### `GET /assets/expiring`

Warranties expiring from today through today + `days` (Retired assets excluded), soonest first.

- **Query** `days`?: number (>= 1, <= 3650, default 365)
- **Query** `limit`?: number (>= 1, <= 100, default 5)
- **Response**: `200` `Page<Asset>`

#### `GET /assets/{assetId}`

- **Response**: `200` `Asset`

#### `PATCH /assets/{assetId}`

Keeps `assignedToId` and `status` consistent: assigned <=> status "Assigned".

- **Body** (JSON): `AssetPatch`
- **Response**: `200` `Asset`

#### `DELETE /assets/{assetId}`

- **Response**: `204` No Content

#### `POST /assets/{assetId}/assign`

- **Body** (JSON): `AssignInput`
- **Response**: `200` `Asset`

#### `POST /assets/{assetId}/unassign`

- **Response**: `200` `Asset`

#### `GET /assets/{assetId}/history`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<AssetAssignment>`

### Helpdesk (tickets)

#### `GET /tickets`

`slaStatus` is one of "Within SLA", "Breached", "Completed". `employeeId` filters by requester.

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `status`?: string
- **Query** `priority`?: string
- **Query** `type`?: string
- **Query** `slaStatus`?: string
- **Query** `assigneeId`?: string
- **Query** `employeeId`?: string
- **Response**: `200` `Page<Ticket>`

#### `POST /tickets`

Server sets id (TKT-####), status Open, dueAt (SLA policy by priority) and slaStatus.

- **Body** (JSON): `TicketInput`
- **Response**: `201` `Ticket`

#### `GET /tickets/summary`

- **Response**: `200` `TicketSummary`

#### `GET /tickets/{ticketId}`

- **Response**: `200` `Ticket`

#### `PATCH /tickets/{ticketId}`

Edit, reassign and change status. A priority change recomputes dueAt from creation time.

- **Body** (JSON): `TicketPatch`
- **Response**: `200` `Ticket`

#### `POST /tickets/{ticketId}/comments`

- **Body** (JSON): `CommentInput`
- **Response**: `201` `Comment`

#### `POST /tickets/{ticketId}/attachments`

- **Body** (multipart/form-data): `file`: File
- **Response**: `201` `Attachment`

#### `DELETE /tickets/{ticketId}/attachments/{attachmentId}`

- **Response**: `204` No Content

#### `POST /tickets/{ticketId}/rating`

- **Body** (JSON): `RatingInput`
- **Response**: `200` `Ticket`

### Skills

#### `GET /skills`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `status`?: string
- **Query** `category`?: string
- **Response**: `200` `Page<Skill>`

#### `POST /skills`

- **Body** (JSON): `SkillInput`
- **Response**: `201` `Skill`

#### `GET /skills/{skillId}`

- **Response**: `200` `Skill`

#### `PATCH /skills/{skillId}`

- **Body** (JSON): `SkillPatch`
- **Response**: `200` `Skill`

#### `DELETE /skills/{skillId}`

- **Response**: `204` No Content

### Clients

#### `GET /clients`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `status`?: string
- **Response**: `200` `Page<Client>`

#### `POST /clients`

- **Body** (JSON): `ClientInput`
- **Response**: `201` `Client`

#### `GET /clients/{clientId}`

- **Response**: `200` `Client`

#### `PATCH /clients/{clientId}`

- **Body** (JSON): `ClientPatch`
- **Response**: `200` `Client`

#### `DELETE /clients/{clientId}`

- **Response**: `204` No Content

#### `GET /clients/{clientId}/jobs`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<Job>`

#### `GET /clients/{clientId}/candidates`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<Candidate>`

#### `GET /clients/{clientId}/stats`

- **Response**: `200` `ClientStats`

### Jobs

#### `GET /jobs`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `status`?: string
- **Query** `clientId`?: string
- **Query** `departmentId`?: string
- **Response**: `200` `Page<Job>`

#### `POST /jobs`

- **Body** (JSON): `JobInput`
- **Response**: `201` `Job`

#### `GET /jobs/{jobId}`

- **Response**: `200` `Job`

#### `PATCH /jobs/{jobId}`

- **Body** (JSON): `JobPatch`
- **Response**: `200` `Job`

#### `DELETE /jobs/{jobId}`

- **Response**: `204` No Content

#### `POST /jobs/{jobId}/publish`

Opens a Closed or On Hold job for applications (jobs have no separate draft status). 409 if it is already Open; 422 if `closingDate` is in the past (update it first). A `postedDate` in the future is moved to today.

- **Response**: `200` `Job`

#### `GET /jobs/{jobId}/applicants`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<Candidate>`

#### `GET /jobs/{jobId}/pipeline`

- **Response**: `200` `StatusCount[]`

#### `GET /jobs/{jobId}/matches`

Employees and external candidates ranked by how many of the job's required skills they have. Aliases count (a "JS" skill matches someone holding "JavaScript"). Only people matching at least one required skill are returned; a job with no required skills has no matches (0%). Candidates who are Rejected or already Joined are excluded.

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<TalentMatch>`

### Candidates

#### `GET /candidates`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `status`?: string
- **Query** `jobId`?: string
- **Query** `recruiterId`?: string
- **Query** `source`?: string
- **Response**: `200` `Page<Candidate>`

#### `POST /candidates`

- **Body** (JSON): `CandidateInput`
- **Response**: `201` `Candidate`

#### `GET /candidates/{candidateId}`

- **Response**: `200` `Candidate`

#### `PATCH /candidates/{candidateId}`

- **Body** (JSON): `CandidatePatch`
- **Response**: `200` `Candidate`

#### `DELETE /candidates/{candidateId}`

Documents and notes go with the candidate; interviews/offers block deletion (409).

- **Response**: `204` No Content

#### `PATCH /candidates/{candidateId}/status`

- **Body** (JSON): `CandidateStatusInput`
- **Response**: `200` `Candidate`

#### `GET /candidates/{candidateId}/documents`

- **Response**: `200` `CandidateDocument[]`

#### `POST /candidates/{candidateId}/documents`

- **Body** (multipart/form-data): `file`: File, `type`: "Resume" | "Offer Letter" | "ID Proof" | "Certificate" | "Experience Letter" | "Other", `name?`: string | null
- **Response**: `201` `CandidateDocument`

#### `DELETE /candidates/{candidateId}/documents/{docId}`

- **Response**: `204` No Content

#### `GET /candidates/{candidateId}/interviews`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<Interview>`

#### `GET /candidates/{candidateId}/offers`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Response**: `200` `Page<Offer>`

#### `GET /candidates/{candidateId}/notes`

- **Response**: `200` `Note[]`

#### `POST /candidates/{candidateId}/notes`

- **Body** (JSON): `NoteInput`
- **Response**: `201` `Note`

### Interviews

#### `GET /interviews`

`from` / `to` accept YYYY-MM-DD or an ISO datetime; a date-only `to` includes that whole day.

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `candidateId`?: string
- **Query** `jobId`?: string
- **Query** `status`?: string
- **Query** `from`?: string
- **Query** `to`?: string
- **Response**: `200` `Page<Interview>`

#### `POST /interviews`

- **Body** (JSON): `InterviewInput`
- **Response**: `201` `Interview`

#### `GET /interviews/{interviewId}`

- **Response**: `200` `Interview`

#### `PATCH /interviews/{interviewId}`

Reschedule, cancel, feedback, rating. Changing scheduledAt on a Scheduled interview marks it Rescheduled. Moving a Completed or Cancelled interview needs an explicit status.

- **Body** (JSON): `InterviewPatch`
- **Response**: `200` `Interview`

#### `DELETE /interviews/{interviewId}`

- **Response**: `204` No Content

### Offers

#### `GET /offers`

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `status`?: string
- **Query** `candidateId`?: string
- **Query** `jobId`?: string
- **Response**: `200` `Page<Offer>`

#### `POST /offers`

Always created as Draft.

- **Body** (JSON): `OfferInput`
- **Response**: `201` `Offer`

#### `GET /offers/stats`

acceptanceRate = Accepted / (Accepted + Rejected + Expired); null until an offer is decided.

- **Response**: `200` `OfferStats`

#### `GET /offers/{offerId}`

- **Response**: `200` `Offer`

#### `PATCH /offers/{offerId}`

Accept / reject / expire a Released offer. Terms (CTC, dates, approver) only change in Draft.

- **Body** (JSON): `OfferPatch`
- **Response**: `200` `Offer`

#### `POST /offers/{offerId}/release`

- **Response**: `200` `Offer`

### Dashboards

#### `GET /dashboard/summary`

- **Response**: `200` `DashboardSummary`

#### `GET /dashboard/employee-distribution`

Headcount (excluding inactive) per department, largest first; empty departments included.

- **Response**: `200` `DepartmentCount[]`

#### `GET /dashboard/ticket-status`

- **Response**: `200` `StatusCount[]`

#### `GET /recruitment/dashboard`

- **Response**: `200` `RecruitmentDashboard`

### Analytics (client reports)

#### `GET /analytics/client-report`

Candidates of a client with their progress phase. Without `jobId` the report spans every requirement (job) of the client; with it, one requirement. `summary.byPhase` always counts every phase (ignores `phase`) so the UI can render filter chips.

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `clientId`: string
- **Query** `jobId`?: string
- **Query** `phase`?: "applied" | "shortlisted" | "l1" | "l2" | "l3" | "selected" | "joined" | "rejected"
- **Response**: `200` `ClientReport`

#### `GET /analytics/supply-demand`

Per client requirement: positions opened vs candidates we submitted, with totals in `summary`. Sortable: clientName, requirementName, positionsOpened, candidatesSubmitted, joined, openGap, jobStatus.

- **Query**: standard list params (`page`, `pageSize`, `sort`, `search`)
- **Query** `clientId`?: string
- **Query** `jobStatus`?: "Open" | "Closed" | "On Hold"
- **Response**: `200` `SupplyDemand`

### Import & export (CSV)

#### `GET /employees/export`

CSV of employees matching the same filters as `GET /employees`.

- **Query** `sort`?: string (default "-createdAt")
- **Query** `search`?: string
- **Query** `departmentId`?: string
- **Query** `teamId`?: string
- **Query** `managerId`?: string
- **Query** `status`?: string
- **Response**: `200` file download (binary)

#### `GET /assets/export`

CSV of assets matching the same filters as `GET /assets`.

- **Query** `sort`?: string (default "-createdAt")
- **Query** `search`?: string
- **Query** `category`?: string
- **Query** `status`?: string
- **Query** `assignedToId`?: string
- **Response**: `200` file download (binary)

#### `GET /candidates/export`

CSV of candidates matching the same filters as `GET /candidates`.

- **Query** `sort`?: string (default "-createdAt")
- **Query** `search`?: string
- **Query** `status`?: string
- **Query** `jobId`?: string
- **Query** `recruiterId`?: string
- **Query** `source`?: string
- **Response**: `200` file download (binary)

#### `GET /jobs/export`

CSV of jobs matching the same filters as `GET /jobs`.

- **Query** `sort`?: string (default "-createdAt")
- **Query** `search`?: string
- **Query** `status`?: string
- **Query** `clientId`?: string
- **Query** `departmentId`?: string
- **Response**: `200` file download (binary)

#### `GET /tickets/export`

CSV of tickets matching the same filters as `GET /tickets`.

- **Query** `sort`?: string (default "-createdAt")
- **Query** `search`?: string
- **Query** `status`?: string
- **Query** `priority`?: string
- **Query** `type`?: string
- **Query** `slaStatus`?: string
- **Query** `assigneeId`?: string
- **Query** `employeeId`?: string
- **Response**: `200` file download (binary)

#### `GET /skills/export`

CSV of skills matching the same filters as `GET /skills`.

- **Query** `sort`?: string (default "-createdAt")
- **Query** `search`?: string
- **Query** `status`?: string
- **Query** `category`?: string
- **Response**: `200` file download (binary)

#### `GET /clients/export`

CSV of clients matching the same filters as `GET /clients`.

- **Query** `sort`?: string (default "-createdAt")
- **Query** `search`?: string
- **Query** `status`?: string
- **Response**: `200` file download (binary)

#### `POST /employees/import`

Bulk-create employees. Upload a CSV (UTF-8; header row required; `,` `;` or tab delimited; max 5 MB / 5000 rows). Columns are matched by header name, case-insensitively, and use the same headers as the export. All-or-nothing: if any row has a problem nothing is imported and `errors` lists every problem with its spreadsheet row number. Use `dryRun=true` to validate first. List cells (skills, aliases, ...) are separated by `;`. Required columns: Employee Code, First Name, Last Name, Email, Title, Role, Department, Team, Join Date. Department, Team (within that department), Manager (employee code, email or full name; may be another row of the same file) and Skills are given by name. Unknown names are reported, never auto-created.

- **Query** `dryRun`?: boolean (default false)
- **Body** (multipart/form-data): `file`: File
- **Response**: `200` `ImportReport`

#### `POST /assets/import`

Bulk-create assets. Upload a CSV (UTF-8; header row required; `,` `;` or tab delimited; max 5 MB / 5000 rows). Columns are matched by header name, case-insensitively, and use the same headers as the export. All-or-nothing: if any row has a problem nothing is imported and `errors` lists every problem with its spreadsheet row number. Use `dryRun=true` to validate first. List cells (skills, aliases, ...) are separated by `;`. Required columns: Name, Serial Number, Category, Purchase Date, Warranty Expiry. `Assigned To` (employee code, email or full name) assigns the asset and sets its status to Assigned.

- **Query** `dryRun`?: boolean (default false)
- **Body** (multipart/form-data): `file`: File
- **Response**: `200` `ImportReport`

#### `POST /skills/import`

Bulk-create skills. Upload a CSV (UTF-8; header row required; `,` `;` or tab delimited; max 5 MB / 5000 rows). Columns are matched by header name, case-insensitively, and use the same headers as the export. All-or-nothing: if any row has a problem nothing is imported and `errors` lists every problem with its spreadsheet row number. Use `dryRun=true` to validate first. List cells (skills, aliases, ...) are separated by `;`. Required column: Name.

- **Query** `dryRun`?: boolean (default false)
- **Body** (multipart/form-data): `file`: File
- **Response**: `200` `ImportReport`

#### `POST /clients/import`

Bulk-create clients. Upload a CSV (UTF-8; header row required; `,` `;` or tab delimited; max 5 MB / 5000 rows). Columns are matched by header name, case-insensitively, and use the same headers as the export. All-or-nothing: if any row has a problem nothing is imported and `errors` lists every problem with its spreadsheet row number. Use `dryRun=true` to validate first. List cells (skills, aliases, ...) are separated by `;`. Required column: Name.

- **Query** `dryRun`?: boolean (default false)
- **Body** (multipart/form-data): `file`: File
- **Response**: `200` `ImportReport`

### Files

#### `GET /files/{stored_name}`

- **Response**: `200` file download (binary)

## Types

`Ref` is `{ id: string; name: string }`. Fields marked `?` are optional (request types: omit to use the default or leave unchanged). `X | null` means the key is always present but may be null. `*Patch` types are for PATCH: send only the fields you want to change.

```ts
interface Asset {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  name: string;
  serialNumber: string;
  category: string;
  brand: string;
  model: string;
  status: "Assigned" | "Available" | "In Repair" | "Retired";
  assignedToId: string | null;
  assignedTo: Ref | null;
  location: string;
  purchaseDate: string /* YYYY-MM-DD */;
  warrantyExpiry: string /* YYYY-MM-DD */;
}

interface AssetAssignment {
  id: string;
  assetId: string;
  employeeId: string;
  employee: Ref;
  assignedAt: string /* ISO 8601 UTC */;
  returnedAt: string /* ISO 8601 UTC */ | null;
  assignedById: string;
  assignedBy: Ref;
}

interface AssetInput {
  name: string;
  serialNumber: string;
  category: string;
  brand?: string;
  model?: string;
  status?: "Assigned" | "Available" | "In Repair" | "Retired";  // default "Available"
  location?: string;
  purchaseDate: string /* YYYY-MM-DD */;
  warrantyExpiry: string /* YYYY-MM-DD */;
  assignedToId?: string | null;
}

interface AssetPatch {
  name?: string | null;
  serialNumber?: string | null;
  category?: string | null;
  brand?: string | null;
  model?: string | null;
  status?: "Assigned" | "Available" | "In Repair" | "Retired" | null;
  location?: string | null;
  purchaseDate?: string /* YYYY-MM-DD */ | null;
  warrantyExpiry?: string /* YYYY-MM-DD */ | null;
  assignedToId?: string | null;
}

interface AssignInput {
  employeeId: string;
}

interface Attachment {
  id: string;
  ticketId: string;
  name: string;
  url: string;
  sizeBytes: number;
  uploadedById: string;
}

interface Birthday {
  id: string;
  name: string;
  birthday: string /* YYYY-MM-DD */;
  departmentId: string;
}

interface Candidate {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  firstName: string;
  lastName: string;
  email: string;
  phone: string;
  currentCompany: string;
  designation: string;
  experience: number;
  noticePeriod: number;
  currentCTC: number;
  expectedCTC: number;
  location: string;
  jobId: string;
  job: Ref;
  skillIds: string[];
  skills: Ref[];
  status: "Applied" | "Screening" | "Technical Round" | "Manager Round" | "HR Round" | "Offer Released" | "Joined" | "Rejected";
  source: string;
  resumeDocId: string | null;
  resumeUrl: string | null;
  recruiterId: string;
  recruiter: Ref;
  referenceId: string | null;
  reference: Ref | null;
}

interface CandidateDocument {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  candidateId: string;
  name: string;
  type: "Resume" | "Offer Letter" | "ID Proof" | "Certificate" | "Experience Letter" | "Other";
  sizeBytes: number;
  url: string;
  uploadedById: string;
  uploadedBy: Ref;
}

interface CandidateInput {
  firstName: string;  // minLength 1
  lastName?: string;
  email: string;
  phone?: string;
  currentCompany?: string;
  designation?: string;
  experience?: number;  // >= 0.0, default 0
  noticePeriod?: number;  // >= 0.0, default 0
  currentCTC?: number;  // >= 0.0, default 0
  expectedCTC?: number;  // >= 0.0, default 0
  location?: string;
  jobId: string;
  skillIds?: string[];
  status?: "Applied" | "Screening" | "Technical Round" | "Manager Round" | "HR Round" | "Offer Released" | "Joined" | "Rejected";  // default "Applied"
  source?: string;
  recruiterId: string;
  referenceId?: string | null;
}

interface CandidatePatch {
  firstName?: string | null;
  lastName?: string | null;
  email?: string | null;
  phone?: string | null;
  currentCompany?: string | null;
  designation?: string | null;
  experience?: number | null;
  noticePeriod?: number | null;
  currentCTC?: number | null;
  expectedCTC?: number | null;
  location?: string | null;
  jobId?: string | null;
  skillIds?: string[] | null;
  status?: "Applied" | "Screening" | "Technical Round" | "Manager Round" | "HR Round" | "Offer Released" | "Joined" | "Rejected" | null;
  source?: string | null;
  recruiterId?: string | null;
  referenceId?: string | null;
}

interface CandidateStatusInput {
  status: "Applied" | "Screening" | "Technical Round" | "Manager Round" | "HR Round" | "Offer Released" | "Joined" | "Rejected";
}

interface ChangePasswordInput {
  currentPassword: string;  // minLength 1
  newPassword: string;
}

interface Client {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  name: string;
  logoUrl: string | null;
  industry: string;
  website: string;
  description: string;
  locations: string[];
  emails: string[];
  phoneNumbers: string[];
  contactPerson: string;
  status: "Active" | "Inactive";
  jobCount: number;
  candidateCount: number;
}

interface ClientInput {
  name: string;  // minLength 1
  logoUrl?: string | null;
  industry?: string;
  website?: string;
  description?: string;
  locations?: string[];
  emails?: string[];
  phoneNumbers?: string[];
  contactPerson?: string;
  status?: "Active" | "Inactive";  // default "Active"
}

interface ClientPatch {
  name?: string | null;
  logoUrl?: string | null;
  industry?: string | null;
  website?: string | null;
  description?: string | null;
  locations?: string[] | null;
  emails?: string[] | null;
  phoneNumbers?: string[] | null;
  contactPerson?: string | null;
  status?: "Active" | "Inactive" | null;
}

interface ClientReport {
  client: Ref;
  job: Ref | null;
  summary: ClientReportSummary;
  data: ClientReportRow[];
  meta: PageMeta;
}

interface ClientReportRow {
  candidateId: string;
  candidateName: string;
  jobId: string;
  position: string;
  phase: string;
  phaseLabel: string;
  status: string;
  interviewScheduled: InterviewScheduled | null;
  recruiter: Ref;
  source: string;
  appliedAt: string /* ISO 8601 UTC */;
}

interface ClientReportSummary {
  total: number;
  byPhase: PhaseCount[];
}

interface ClientStats {
  jobCount: number;
  openJobCount: number;
  candidateCount: number;
  joinedCount: number;
  pipeline: StatusCount[];
}

interface Comment {
  id: string;
  ticketId: string;
  authorId: string;
  author: Ref;
  message: string;
  createdAt: string /* ISO 8601 UTC */;
}

interface CommentInput {
  message: string;  // minLength 1
}

interface CurrentUser {
  id: string;
  username: string;
  name: string;
  role: string;
  permissions: string[];
  mustChangePassword: boolean;
}

interface DashboardSummary {
  employees: number;
  onboardingEmployees: number;
  offboardingEmployees: number;
  assets: number;
  assignedAssets: number;
  availableAssets: number;
  openTickets: number;
  breachedTickets: number;
  openJobs: number;
  candidates: number;
}

interface Department {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  name: string;
  headId: string | null;
  head: Ref | null;
}

interface DepartmentCount {
  departmentId: string;
  name: string;
  count: number;
}

interface DepartmentInput {
  name: string;
  headId?: string | null;
}

interface DepartmentPatch {
  name?: string | null;
  headId?: string | null;
}

interface DocEmployee {
  id: string;
  name: string;
  title: string;
  departmentId: string;
  department: Ref;
}

interface DocumentsMeta {
  totalDocuments: number;
  employees: number;
  withDocuments: number;
  withoutDocuments: number;
}

interface DocumentsResponse {
  data: EmployeeDocumentGroup[];
  meta: DocumentsMeta;
}

interface EmergencyContact {
  name: string;
  relationship: string;
  phone: string;
  email?: string | null;
  id: string;
  employeeId: string;
}

interface EmergencyContactInput {
  name: string;
  relationship: string;
  phone: string;
  email?: string | null;
}

interface EmergencyContactPatch {
  name?: string | null;
  relationship?: string | null;
  phone?: string | null;
  email?: string | null;
}

interface Employee {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  employeeCode: string;
  firstName: string;
  lastName: string;
  email: string;
  phone: string;
  birthday: string /* YYYY-MM-DD */ | null;
  gender: string | null;
  nationality: string | null;
  maritalStatus: string | null;
  bloodGroup: string | null;
  address: string | null;
  city: string | null;
  state: string | null;
  country: string | null;
  postalCode: string | null;
  title: string;
  role: string;
  departmentId: string;
  department: Ref;
  teamId: string;
  team: Ref;
  managerId: string | null;
  manager: Ref | null;
  status: "active" | "onboarding" | "offboarding" | "probation" | "inactive";
  employmentType: "full-time" | "part-time" | "contract" | "intern";
  workMode: "office" | "hybrid" | "remote" | null;
  joinDate: string /* YYYY-MM-DD */;
  workAnniversary: string /* YYYY-MM-DD */ | null;
  location: string;
  currentProject: string | null;
  experience: number | null;
  currentSalary: number | null;
  currency: string | null;
  noticePeriod: string | null;
  skillIds: string[];
  skills: Ref[];
  expertiseTags: string[] | null;
  certifications: string[] | null;
  emergencyContacts: EmergencyContact[];
  employmentHistory: EmploymentHistory[];
  onboardingTasks: OnboardingTask[];
  offboardingSteps: OffboardingStep[];
  permissions: Permission[];
  probation: Probation | null;
}

interface EmployeeDocument {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  employeeId: string;
  employee: Ref;
  name: string;
  type: string;
  sizeBytes: number;
  url: string;
  uploadedById: string;
  uploadedBy: Ref;
}

interface EmployeeDocumentGroup {
  employeeId: string;
  employee: DocEmployee;
  documents: EmployeeDocument[];
}

interface EmployeeInput {
  employeeCode: string;
  firstName: string;
  lastName: string;
  email: string;
  phone?: string;
  birthday?: string /* YYYY-MM-DD */ | null;
  gender?: string | null;
  nationality?: string | null;
  maritalStatus?: string | null;
  bloodGroup?: string | null;
  address?: string | null;
  city?: string | null;
  state?: string | null;
  country?: string | null;
  postalCode?: string | null;
  title: string;
  role: string;
  departmentId: string;
  teamId: string;
  managerId?: string | null;
  status?: "active" | "onboarding" | "offboarding" | "probation" | "inactive";  // default "active"
  employmentType?: "full-time" | "part-time" | "contract" | "intern";  // default "full-time"
  workMode?: "office" | "hybrid" | "remote" | null;
  joinDate: string /* YYYY-MM-DD */;
  workAnniversary?: string /* YYYY-MM-DD */ | null;
  location?: string;
  currentProject?: string | null;
  experience?: number | null;
  currentSalary?: number | null;
  currency?: string | null;
  noticePeriod?: string | null;
  skillIds?: string[];
  expertiseTags?: string[] | null;
  certifications?: string[] | null;
}

interface EmployeePatch {
  employeeCode?: string | null;
  firstName?: string | null;
  lastName?: string | null;
  email?: string | null;
  phone?: string | null;
  birthday?: string /* YYYY-MM-DD */ | null;
  gender?: string | null;
  nationality?: string | null;
  maritalStatus?: string | null;
  bloodGroup?: string | null;
  address?: string | null;
  city?: string | null;
  state?: string | null;
  country?: string | null;
  postalCode?: string | null;
  title?: string | null;
  role?: string | null;
  departmentId?: string | null;
  teamId?: string | null;
  managerId?: string | null;
  status?: "active" | "onboarding" | "offboarding" | "probation" | "inactive" | null;
  employmentType?: "full-time" | "part-time" | "contract" | "intern" | null;
  workMode?: "office" | "hybrid" | "remote" | null;
  joinDate?: string /* YYYY-MM-DD */ | null;
  workAnniversary?: string /* YYYY-MM-DD */ | null;
  location?: string | null;
  currentProject?: string | null;
  experience?: number | null;
  currentSalary?: number | null;
  currency?: string | null;
  noticePeriod?: string | null;
  skillIds?: string[] | null;
  expertiseTags?: string[] | null;
  certifications?: string[] | null;
}

interface EmploymentHistory {
  id: string;
  employeeId: string;
  title: string;
  departmentId: string;
  department: Ref;
  startDate: string /* YYYY-MM-DD */;
  endDate: string /* YYYY-MM-DD */ | null;
  type: string;
}

interface EmploymentHistoryInput {
  title: string;
  departmentId: string;
  startDate: string /* YYYY-MM-DD */;
  endDate?: string /* YYYY-MM-DD */ | null;
  type: string;
}

interface EmploymentHistoryPatch {
  title?: string | null;
  departmentId?: string | null;
  startDate?: string /* YYYY-MM-DD */ | null;
  endDate?: string /* YYYY-MM-DD */ | null;
  type?: string | null;
}

interface ImportReport {
  dryRun: boolean;
  total: number;
  valid: number;
  created: number;
  errors: RowError[];
}

interface Interview {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  candidateId: string;
  candidate: Ref;
  jobId: string;
  job: Ref;
  round: "Screening" | "Technical Round" | "Manager Round" | "HR Round";
  interviewerId: string;
  interviewer: Ref;
  scheduledAt: string /* ISO 8601 UTC */;
  duration: number;
  mode: "Online" | "Office" | "Phone";
  meetingLink: string | null;
  status: "Scheduled" | "Completed" | "Cancelled" | "Rescheduled";
  feedback: string | null;
  rating: number | null;
  recommendation: "Hire" | "Proceed" | "Hold" | "Reject" | null;
}

interface InterviewInput {
  candidateId: string;
  jobId: string;
  round: "Screening" | "Technical Round" | "Manager Round" | "HR Round";
  interviewerId: string;
  scheduledAt: string /* ISO 8601 UTC */;
  duration?: number;  // >= 1.0, default 60
  mode: "Online" | "Office" | "Phone";
  meetingLink?: string | null;
}

interface InterviewPatch {
  round?: "Screening" | "Technical Round" | "Manager Round" | "HR Round" | null;
  interviewerId?: string | null;
  scheduledAt?: string /* ISO 8601 UTC */ | null;
  duration?: number | null;  // >= 1.0
  mode?: "Online" | "Office" | "Phone" | null;
  meetingLink?: string | null;
  status?: "Scheduled" | "Completed" | "Cancelled" | "Rescheduled" | null;
  feedback?: string | null;
  rating?: number | null;  // >= 1.0, <= 5.0
  recommendation?: "Hire" | "Proceed" | "Hold" | "Reject" | null;
}

interface InterviewScheduled {
  round: string;
  scheduledAt: string /* ISO 8601 UTC */;
  mode: string;
}

interface Job {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  title: string;
  description: string;
  clientId: string;
  client: Ref;
  departmentId: string;
  department: Ref;
  employmentType: string;
  experience: string;
  location: string;
  workMode: string;
  vacancies: number;
  status: "Open" | "Closed" | "On Hold";
  skillIds: string[];
  skills: Ref[];
  responsibilities: string[];
  requirements: string[];
  benefits: string[];
  postedDate: string /* YYYY-MM-DD */;
  closingDate: string /* YYYY-MM-DD */ | null;
  applicantCount: number;
}

interface JobInput {
  title: string;  // minLength 1
  description?: string;
  clientId: string;
  departmentId: string;
  employmentType?: string;
  experience?: string;
  location?: string;
  workMode?: string;
  vacancies?: number;  // >= 0.0, default 1
  status?: "Open" | "Closed" | "On Hold";  // default "Open"
  skillIds?: string[];
  responsibilities?: string[];
  requirements?: string[];
  benefits?: string[];
  postedDate?: string /* YYYY-MM-DD */ | null;
  closingDate?: string /* YYYY-MM-DD */ | null;
}

interface JobPatch {
  title?: string | null;
  description?: string | null;
  clientId?: string | null;
  departmentId?: string | null;
  employmentType?: string | null;
  experience?: string | null;
  location?: string | null;
  workMode?: string | null;
  vacancies?: number | null;
  status?: "Open" | "Closed" | "On Hold" | null;
  skillIds?: string[] | null;
  responsibilities?: string[] | null;
  requirements?: string[] | null;
  benefits?: string[] | null;
  postedDate?: string /* YYYY-MM-DD */ | null;
  closingDate?: string /* YYYY-MM-DD */ | null;
}

interface LoginInput {
  username: string;  // minLength 1
  password: string;  // minLength 1
}

interface Note {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  candidateId: string;
  authorId: string;
  author: Ref;
  message: string;
}

interface NoteInput {
  message: string;  // minLength 1
}

interface OffboardingStep {
  id: string;
  employeeId: string;
  title: string;
  description: string;
  status: "pending" | "in-progress" | "completed";
  ownerId: string;
  owner: Ref;
}

interface OffboardingStepInput {
  title: string;
  description?: string;
  status?: "pending" | "in-progress" | "completed";  // default "pending"
  ownerId: string;
}

interface OffboardingStepPatch {
  title?: string | null;
  description?: string | null;
  status?: "pending" | "in-progress" | "completed" | null;
  ownerId?: string | null;
}

interface Offer {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  candidateId: string;
  candidate: Ref;
  jobId: string;
  job: Ref;
  offeredCTC: number;
  currency: string;
  joiningDate: string /* YYYY-MM-DD */;
  offerDate: string /* YYYY-MM-DD */;
  expiryDate: string /* YYYY-MM-DD */;
  status: "Draft" | "Released" | "Accepted" | "Rejected" | "Expired";
  approvedById: string;
  approvedBy: Ref;
  remarks: string | null;
}

interface OfferInput {
  candidateId: string;
  jobId: string;
  approvedById: string;
  offeredCTC: number;  // > 0.0
  currency?: string;  // default "INR"
  joiningDate: string /* YYYY-MM-DD */;
  offerDate: string /* YYYY-MM-DD */;
  expiryDate: string /* YYYY-MM-DD */;
  remarks?: string | null;
}

interface OfferPatch {
  status?: "Accepted" | "Rejected" | "Expired" | null;
  approvedById?: string | null;
  offeredCTC?: number | null;  // > 0.0
  currency?: string | null;
  joiningDate?: string /* YYYY-MM-DD */ | null;
  offerDate?: string /* YYYY-MM-DD */ | null;
  expiryDate?: string /* YYYY-MM-DD */ | null;
  remarks?: string | null;
}

interface OfferStats {
  total: number;
  byStatus: StatusCount[];
  acceptanceRate: number | null;
}

interface OnboardingTask {
  id: string;
  employeeId: string;
  title: string;
  category: string;
  completed: boolean;
  dueDate: string /* YYYY-MM-DD */ | null;
  assigneeId: string | null;
  assignee: Ref | null;
}

interface OnboardingTaskInput {
  title: string;
  category?: string;
  completed?: boolean;  // default false
  dueDate?: string /* YYYY-MM-DD */ | null;
  assigneeId?: string | null;
}

interface OnboardingTaskPatch {
  title?: string | null;
  category?: string | null;
  completed?: boolean | null;
  dueDate?: string /* YYYY-MM-DD */ | null;
  assigneeId?: string | null;
}

interface PageMeta {
  page: number;
  pageSize: number;
  total: number;
}

interface Permission {
  id: string;
  employeeId: string;
  name: string;
  granted: boolean;
}

interface PermissionGroup {
  module: string;
  permissions: PermissionItem[];
}

interface PermissionItem {
  key: string;
  action: string;
}

interface PermissionItemInput {
  id?: string | null;
  name?: string | null;
  granted: boolean;
}

interface PhaseCount {
  phase: string;
  label: string;
  count: number;
}

interface PriorityCount {
  priority: string;
  count: number;
}

interface Probation {
  isOnProbation: boolean;
  startDate?: string /* YYYY-MM-DD */ | null;
  endDate?: string /* YYYY-MM-DD */ | null;
  reviewDate?: string /* YYYY-MM-DD */ | null;
  status?: "ongoing" | "confirmed" | "extended" | null;
  id: string;
  employeeId: string;
}

interface ProbationInput {
  isOnProbation: boolean;
  startDate?: string /* YYYY-MM-DD */ | null;
  endDate?: string /* YYYY-MM-DD */ | null;
  reviewDate?: string /* YYYY-MM-DD */ | null;
  status?: "ongoing" | "confirmed" | "extended" | null;
}

interface RatingInput {
  satisfaction: number;  // >= 1.0, <= 5.0
}

interface RecruitmentDashboard {
  stats: RecruitmentStats;
  pipeline: StatusCount[];
  sources: SourceCount[];
}

interface RecruitmentStats {
  openJobs: number;
  totalCandidates: number;
  interviewsScheduled: number;
  offersReleased: number;
  joined: number;
}

interface Ref {
  id: string;
  name: string;
}

interface ResetPasswordInput {
  newPassword: string;
}

interface Role {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  name: string;
  description: string;
  permissions: string[];
  isSystem: boolean;
  userCount: number;
}

interface RoleInput {
  name: string;  // minLength 1
  description?: string;
  permissions?: string[];
}

interface RolePatch {
  name?: string | null;  // minLength 1
  description?: string | null;
  permissions?: string[] | null;
}

interface RowError {
  row: number;
  field?: string | null;
  message: string;
}

interface Skill {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  name: string;
  category: string;
  description: string;
  aliases: string[];
  status: "Active" | "Inactive";
  candidateCount: number;
  jobCount: number;
}

interface SkillInput {
  name: string;  // minLength 1
  category?: string;
  description?: string;
  aliases?: string[];
  status?: "Active" | "Inactive";  // default "Active"
}

interface SkillPatch {
  name?: string | null;
  category?: string | null;
  description?: string | null;
  aliases?: string[] | null;
  status?: "Active" | "Inactive" | null;
}

interface SlaCount {
  slaStatus: string;
  count: number;
}

interface SourceCount {
  source: string;
  count: number;
}

interface StatusCount {
  status: string;
  count: number;
}

interface SupplyDemand {
  data: SupplyDemandRow[];
  meta: PageMeta;
  summary: SupplyDemandSummary;
}

interface SupplyDemandRow {
  clientId: string;
  clientName: string;
  jobId: string;
  requirementName: string;
  jobStatus: string;
  positionsOpened: number;
  candidatesSubmitted: number;
  selected: number;
  joined: number;
  openGap: number;
  coverage: number | null;
}

interface SupplyDemandSummary {
  positionsOpened: number;
  candidatesSubmitted: number;
  selected: number;
  joined: number;
  openGap: number;
}

interface TalentMatch {
  id: string;
  jobId: string;
  subjectId: string;
  type: "Employee" | "External Candidate";
  name: string;
  currentCompany: string;
  noticePeriod: number;
  currentSalary: number;
  expectedSalary: number;
  experience: number;
  matchedSkillIds: string[];
  matchedSkills: Ref[];
  matchPercentage: number;
  profileUrl: string;
}

interface Team {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  name: string;
  departmentId: string;
  department: Ref;
  leadId: string | null;
  lead: Ref | null;
}

interface TeamInput {
  name: string;
  departmentId: string;
  leadId?: string | null;
}

interface TeamPatch {
  name?: string | null;
  departmentId?: string | null;
  leadId?: string | null;
}

interface Ticket {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  subject: string;
  description: string;
  type: "Hardware" | "Software" | "Access" | "Asset";
  priority: "High" | "Medium" | "Low";
  status: "Open" | "In Progress" | "Pending Approval" | "Escalated" | "Resolved" | "Closed";
  employeeId: string;
  requester: Ref;
  assigneeId: string | null;
  assignee: Ref | null;
  departmentId: string;
  department: Ref;
  dueAt: string /* ISO 8601 UTC */;
  slaStatus: "Within SLA" | "Breached" | "Completed";
  satisfaction: number | null;
  comments: Comment[];
  attachments: Attachment[];
}

interface TicketInput {
  subject: string;  // minLength 1
  description?: string;
  type: "Hardware" | "Software" | "Access" | "Asset";
  priority: "High" | "Medium" | "Low";
  employeeId: string;
  assigneeId?: string | null;
  departmentId: string;
}

interface TicketPatch {
  subject?: string | null;
  description?: string | null;
  type?: "Hardware" | "Software" | "Access" | "Asset" | null;
  priority?: "High" | "Medium" | "Low" | null;
  employeeId?: string | null;
  assigneeId?: string | null;
  departmentId?: string | null;
  status?: "Open" | "In Progress" | "Pending Approval" | "Escalated" | "Resolved" | "Closed" | null;
}

interface TicketSummary {
  total: number;
  byStatus: StatusCount[];
  byPriority: PriorityCount[];
  bySla: SlaCount[];
  averageCsat: number | null;
}

interface Token {
  accessToken: string;
  tokenType?: "bearer";  // default "bearer"
  expiresIn: number;
  csrfToken?: string | null;
  user: CurrentUser;
}

interface User {
  id: string;
  createdAt: string /* ISO 8601 UTC */;
  updatedAt: string /* ISO 8601 UTC */;
  username: string;
  name: string;
  email: string | null;
  roleId: string;
  role: Ref;
  status: string;
  mustChangePassword: boolean;
  lastLoginAt: string /* ISO 8601 UTC */ | null;
  employeeId: string | null;
}

interface UserInput {
  username: string;
  name: string;  // minLength 1
  email?: string | null;
  roleId: string;
  password: string;
  status?: "active" | "disabled";  // default "active"
  employeeId?: string | null;
  mustChangePassword?: boolean;  // default true
}

interface UserPatch {
  name?: string | null;
  email?: string | null;
  roleId?: string | null;
  status?: "active" | "disabled" | null;
  employeeId?: string | null;
}
```
