"""CSV export (any list screen, honouring its filters) and import (bulk create).

Registered before the resource routers so `/employees/export` is not read as `/employees/{id}`.
"""

from datetime import date

from fastapi import APIRouter, Depends, File, Query, UploadFile

from app.api.deps import DB, CurrentUserDep, ListParams, require_any, require_permission
from app.api.v1.assets import list_assets_core
from app.api.v1.candidates import list_candidates_core
from app.api.v1.clients import list_clients_core
from app.api.v1.employees import list_employees_core
from app.api.v1.jobs import list_jobs_core
from app.api.v1.skills import list_skills_core
from app.api.v1.tickets import list_tickets_core
from app.schemas.data_transfer import ImportReport
from app.services import exports, imports
from app.services.csv_io import MAX_EXPORT_ROWS, csv_response, read_csv

router = APIRouter(tags=["import-export"])

CSV = {200: {"content": {"text/csv": {}}, "description": "CSV file (UTF-8 with BOM)"}}
SORT = Query("-createdAt", description="Same format as the list endpoint")
SEARCH = Query(None, description="Same as the list endpoint's search")


async def _collect(core, db, sort: str, search: str | None, **filters) -> list:
    """Walk every page of a list endpoint's core query (same filters, same ordering)."""
    items: list = []
    page = 1
    while True:
        res = await core(db, ListParams(page=page, page_size=200, sort=sort, search=search), **filters)
        items.extend(res.data)
        if not res.data or len(items) >= res.meta.total or len(items) >= MAX_EXPORT_ROWS:
            return items[:MAX_EXPORT_ROWS]
        page += 1


def _csv(columns, items, name: str):
    return csv_response(
        [h for h, _ in columns],
        [[fn(i) for _, fn in columns] for i in items],
        f"{name}-{date.today().isoformat()}.csv",
    )


# ---- export ---------------------------------------------------------------------
@router.get("/employees/export", dependencies=[Depends(require_permission("employees:export"))], responses=CSV)
async def export_employees(
    db: DB,
    _u: CurrentUserDep,
    sort: str = SORT,
    search: str | None = SEARCH,
    department_id: str | None = Query(None, alias="departmentId"),
    team_id: str | None = Query(None, alias="teamId"),
    manager_id: str | None = Query(None, alias="managerId"),
    status: str | None = Query(None),
):
    """CSV of employees matching the same filters as `GET /employees`."""
    items = await _collect(
        list_employees_core, db, sort, search,
        department_id=department_id, team_id=team_id, manager_id=manager_id, status=status,
    )
    return _csv(exports.EMPLOYEES, items, "employees")


@router.get("/assets/export", dependencies=[Depends(require_permission("assets:export"))], responses=CSV)
async def export_assets(
    db: DB,
    _u: CurrentUserDep,
    sort: str = SORT,
    search: str | None = SEARCH,
    category: str | None = Query(None),
    status: str | None = Query(None),
    assigned_to_id: str | None = Query(None, alias="assignedToId"),
):
    """CSV of assets matching the same filters as `GET /assets`."""
    items = await _collect(
        list_assets_core, db, sort, search, category=category, status=status, assigned_to_id=assigned_to_id
    )
    return _csv(exports.ASSETS, items, "assets")


@router.get("/candidates/export", dependencies=[Depends(require_permission("recruitment:export"))], responses=CSV)
async def export_candidates(
    db: DB,
    _u: CurrentUserDep,
    sort: str = SORT,
    search: str | None = SEARCH,
    status: str | None = Query(None),
    job_id: str | None = Query(None, alias="jobId"),
    recruiter_id: str | None = Query(None, alias="recruiterId"),
    source: str | None = Query(None),
):
    """CSV of candidates matching the same filters as `GET /candidates`."""
    items = await _collect(
        list_candidates_core, db, sort, search,
        status=status, job_id=job_id, recruiter_id=recruiter_id, source=source,
    )
    return _csv(exports.CANDIDATES, items, "candidates")


@router.get("/jobs/export", dependencies=[Depends(require_permission("recruitment:export"))], responses=CSV)
async def export_jobs(
    db: DB,
    _u: CurrentUserDep,
    sort: str = SORT,
    search: str | None = SEARCH,
    status: str | None = Query(None),
    client_id: str | None = Query(None, alias="clientId"),
    department_id: str | None = Query(None, alias="departmentId"),
):
    """CSV of jobs matching the same filters as `GET /jobs`."""
    items = await _collect(
        list_jobs_core, db, sort, search, status=status, client_id=client_id, department_id=department_id
    )
    return _csv(exports.JOBS, items, "jobs")


@router.get("/tickets/export", dependencies=[Depends(require_permission("helpdesk:view"))], responses=CSV)
async def export_tickets(
    db: DB,
    _u: CurrentUserDep,
    sort: str = SORT,
    search: str | None = SEARCH,
    status: str | None = Query(None),
    priority: str | None = Query(None),
    type: str | None = Query(None),
    sla: str | None = Query(None, alias="slaStatus"),
    assignee_id: str | None = Query(None, alias="assigneeId"),
    employee_id: str | None = Query(None, alias="employeeId"),
):
    """CSV of tickets matching the same filters as `GET /tickets`."""
    items = await _collect(
        list_tickets_core, db, sort, search,
        status=status, priority=priority, type=type, sla=sla, assignee_id=assignee_id, employee_id=employee_id,
    )
    return _csv(exports.TICKETS, items, "tickets")


@router.get("/skills/export", dependencies=[Depends(require_any("employees:export", "recruitment:export"))], responses=CSV)
async def export_skills(
    db: DB,
    _u: CurrentUserDep,
    sort: str = SORT,
    search: str | None = SEARCH,
    status: str | None = Query(None),
    category: str | None = Query(None),
):
    """CSV of skills matching the same filters as `GET /skills`."""
    items = await _collect(list_skills_core, db, sort, search, status=status, category=category)
    return _csv(exports.SKILLS, items, "skills")


@router.get("/clients/export", dependencies=[Depends(require_permission("recruitment:export"))], responses=CSV)
async def export_clients(
    db: DB,
    _u: CurrentUserDep,
    sort: str = SORT,
    search: str | None = SEARCH,
    status: str | None = Query(None),
):
    """CSV of clients matching the same filters as `GET /clients`."""
    items = await _collect(list_clients_core, db, sort, search, status=status)
    return _csv(exports.CLIENTS, items, "clients")


# ---- import ---------------------------------------------------------------------
DRY = Query(False, alias="dryRun", description="Validate only; nothing is written")

_IMPORT_DOC = (
    "Upload a CSV (UTF-8; header row required; `,` `;` or tab delimited; max 5 MB / 5000 rows). "
    "Columns are matched by header name, case-insensitively, and use the same headers as the export. "
    "All-or-nothing: if any row has a problem nothing is imported and `errors` lists every problem "
    "with its spreadsheet row number. Use `dryRun=true` to validate first. "
    "List cells (skills, aliases, ...) are separated by `;`."
)


@router.post("/employees/import", dependencies=[Depends(require_permission("employees:create"))], response_model=ImportReport)
async def import_employees(
    db: DB, _u: CurrentUserDep, file: UploadFile = File(...), dry_run: bool = DRY
):
    rows = await read_csv(file, imports.EMPLOYEE_REQUIRED)
    return await imports.import_employees(db, rows, dry_run)


import_employees.__doc__ = (
    "Bulk-create employees. " + _IMPORT_DOC + " Required columns: Employee Code, First Name, Last Name, "
    "Email, Title, Role, Department, Team, Join Date. Department, Team (within that department), "
    "Manager (employee code, email or full name; may be another row of the same file) and Skills "
    "are given by name. Unknown names are reported, never auto-created."
)


@router.post("/assets/import", dependencies=[Depends(require_permission("assets:create"))], response_model=ImportReport)
async def import_assets(
    db: DB, user: CurrentUserDep, file: UploadFile = File(...), dry_run: bool = DRY
):
    rows = await read_csv(file, imports.ASSET_REQUIRED)
    return await imports.import_assets(db, rows, dry_run, user.id)


import_assets.__doc__ = (
    "Bulk-create assets. " + _IMPORT_DOC + " Required columns: Name, Serial Number, Category, "
    "Purchase Date, Warranty Expiry. `Assigned To` (employee code, email or full name) assigns the "
    "asset and sets its status to Assigned."
)


@router.post("/skills/import", dependencies=[Depends(require_any("employees:create", "recruitment:create"))], response_model=ImportReport)
async def import_skills(
    db: DB, _u: CurrentUserDep, file: UploadFile = File(...), dry_run: bool = DRY
):
    rows = await read_csv(file, imports.SKILL_REQUIRED)
    return await imports.import_skills(db, rows, dry_run)


import_skills.__doc__ = "Bulk-create skills. " + _IMPORT_DOC + " Required column: Name."


@router.post("/clients/import", dependencies=[Depends(require_permission("recruitment:create"))], response_model=ImportReport)
async def import_clients(
    db: DB, _u: CurrentUserDep, file: UploadFile = File(...), dry_run: bool = DRY
):
    rows = await read_csv(file, imports.CLIENT_REQUIRED)
    return await imports.import_clients(db, rows, dry_run)


import_clients.__doc__ = "Bulk-create clients. " + _IMPORT_DOC + " Required column: Name."
