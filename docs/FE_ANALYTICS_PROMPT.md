# Frontend prompt: Analytics > Client Reports

Paste everything below the line into your frontend AI assistant / hand it to the FE developer.

---

You are working on the Ops Pilot Next.js frontend (TypeScript). Build an **Analytics > Client Reports** page that consumes the
new backend API (`/api/v1`). Match the existing app's UI kit, layout, data-fetching and table conventions; do not introduce a new
UI library. All JSON is camelCase, timestamps are ISO 8601 UTC.

## 0. Conventions already used by the backend
- Auth: every request needs `Authorization: Bearer <accessToken>` (from `POST /auth/login`). Reuse the existing fetch helper.
- Errors: `{ "error": { "code": string, "message": string, "fields"?: Record<string,string> } }`.
  401 -> redirect to login; 403 (`forbidden`) -> show "You don't have access to this report"; 422 -> show `fields` next to inputs.
  403 `password_change_required` -> send the user to the change-password screen.
- Lists: `page` (1-based), `pageSize` (max 200), `sort` (`field` or `-field` for desc), `search`.
- Show the **Analytics** menu item / page only if `GET /me` -> `permissions` includes `"analytics:view"`.

## 1. Page structure
Route `/analytics/client-reports` with two tabs: **Client Report** and **Supply & Demand**.
Keep all filters in the URL query string (shareable links, back button works) and refetch on change (debounce search 300 ms).
Each tab needs loading skeleton, empty state, and an error state with retry.

## 2. Tab 1: Client Report  (`GET /analytics/client-report`)
Filters
- **Client** (required): single select fed by `GET /clients?pageSize=200&sort=name` (`data[].id`, `data[].name`). No data is requested until a client is chosen.
- **Requirement**: select with first option **"All requirements"** (default, omit `jobId`), then jobs from
  `GET /jobs?clientId=<id>&pageSize=200` (`data[].id`, `data[].title`). Reset to "All requirements" when the client changes.
- **Phase chips**: one chip per `summary.byPhase` item showing `label (count)`; clicking sets `phase=<key>`; an "All (total)" chip clears it.
  The counts always cover every phase even when one is selected (that is intentional backend behaviour).
- **Search** (candidate name, email, position).

Request: `GET /analytics/client-report?clientId=cli_x[&jobId=job_y][&phase=l1][&search=..][&page=1&pageSize=20][&sort=-createdAt]`
Sortable: `firstName, lastName, status, source, experience, createdAt`.

Response
```ts
type PhaseKey = "applied"|"shortlisted"|"l1"|"l2"|"l3"|"selected"|"joined"|"rejected";
interface Ref { id: string; name: string }
interface ClientReport {
  client: Ref;
  job: Ref | null;                       // null = all requirements
  summary: { total: number; byPhase: { phase: PhaseKey; label: string; count: number }[] };
  data: ClientReportRow[];
  meta: { total: number; page: number; pageSize: number };
}
interface ClientReportRow {
  candidateId: string; candidateName: string;
  jobId: string; position: string;       // requirement / job title
  phase: PhaseKey; phaseLabel: string;   // e.g. "L1 (Technical)"
  status: string;                        // raw candidate status
  interviewScheduled: { round: "Screening"|"Technical Round"|"Manager Round"|"HR Round"; scheduledAt: string; mode: "Online"|"Office"|"Phone" } | null;
  recruiter: Ref; source: string; appliedAt: string;
}
```
Example row
```json
{ "candidateId":"cnd_1","candidateName":"Rohan Desai","jobId":"job_1","position":"Senior Backend Engineer",
  "phase":"l2","phaseLabel":"L2 (Manager)","status":"Manager Round",
  "interviewScheduled":{"round":"Manager Round","scheduledAt":"2026-12-15T11:00:00Z","mode":"Online"},
  "recruiter":{"id":"emp_1","name":"Sneha Kulkarni"},"source":"LinkedIn","appliedAt":"2026-11-20T09:30:00Z" }
```
Table columns
- **All requirements mode** (`jobId` not set): Candidate | Position | Phase | Interview | Recruiter | Source | Applied.
- **Per requirement mode**: show the requirement name as the table title/header and drop the Position column:
  Candidate | Phase | Interview | Recruiter | Source | Applied.
- **Phase**: coloured badge using `phaseLabel` (applied gray, shortlisted blue, l1/l2/l3 indigo shades, selected green, joined emerald, rejected red).
  Also render a small 8-step progress indicator (applied -> shortlisted -> L1 -> L2 -> L3 -> selected -> joined) with the current step highlighted; rejected shows a red end state.
- **Interview**: when `interviewScheduled` is set show `"<L1|L2|L3|Screening> scheduled - 15 Dec, 11:00 (Online)"` (map Technical Round=L1, Manager Round=L2, HR Round=L3), otherwise "-". Format in the user's local time zone.
- Server-side pagination and sorting; clicking a candidate opens the existing candidate detail route.
- Above the table show a summary bar: total candidates and the phase counts.

## 3. Tab 2: Supply & Demand  (`GET /analytics/supply-demand`)
Filters: **Client** (optional, "All clients"), **Requirement status** (All / Open / Closed / On Hold -> `jobStatus`), **Search** (client or requirement).

Request: `GET /analytics/supply-demand[?clientId=..][&jobStatus=Open][&search=..][&page=1&pageSize=20][&sort=clientName]`
Sortable: `clientName, requirementName, positionsOpened, candidatesSubmitted, joined, openGap, jobStatus` (default: client then requirement).

Response
```ts
interface SupplyDemand {
  data: {
    clientId: string; clientName: string; jobId: string; requirementName: string; jobStatus: "Open"|"Closed"|"On Hold";
    positionsOpened: number;       // demand: client's vacancies
    candidatesSubmitted: number;   // supply: candidates we put forward
    selected: number;              // currently at Offer Released
    joined: number;
    openGap: number;               // max(positionsOpened - joined, 0)
    coverage: number | null;       // candidatesSubmitted / positionsOpened (null if 0 positions); 1.5 = 150%
  }[];
  meta: { total: number; page: number; pageSize: number };
  summary: { positionsOpened: number; candidatesSubmitted: number; selected: number; joined: number; openGap: number }; // across ALL pages
}
```
Table columns: Client | Requirement | Status | Positions opened | Candidates submitted | Selected | Joined | Open gap | Coverage.
- Coverage: progress bar capped visually at 100%, label shows the real percentage; red below 100%, green at or above.
- Highlight rows where `openGap > 0` and `candidatesSubmitted === 0` as "No supply".
- Render a sticky **totals row** from `summary` (not by summing the visible page). Optionally KPI cards for the same totals above the table.

## 4. Implementation requirements
- Create typed API functions (`getClientReport`, `getSupplyDemand`) and the TS types above; no `any`.
- Use the existing data-fetching library (React Query/SWR if present) with the filters as the cache key; keep previous data while paging.
- Responsive: horizontally scrollable tables on small screens, filters wrap. Accessible: labelled selects, chips are buttons with `aria-pressed`, badges not colour-only (text label included).
- Add a "Download CSV" button placeholder only if the backend exposes it later; do not call endpoints that are not listed here.
- Provide basic tests/storybook-style mock data for both tabs using the example payloads above.
