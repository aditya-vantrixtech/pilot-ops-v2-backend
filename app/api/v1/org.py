from fastapi import APIRouter, Query, Response
from sqlalchemy import select

from app.api.deps import DB, CurrentUserDep, ListQuery, paginate
from app.api.helpers import apply_patch, get_or_404, validate_refs
from app.models.employee import Employee
from app.models.org import Department, Team, department_load_options, team_load_options
from app.schemas.common import Page, partial
from app.schemas.org import DepartmentIn, DepartmentOut, TeamIn, TeamOut

router = APIRouter(tags=["org"])
DepartmentPatch = partial(DepartmentIn, "DepartmentPatch")
TeamPatch = partial(TeamIn, "TeamPatch")


# ---- departments ----------------------------------------------------------
@router.get("/departments", response_model=Page[DepartmentOut])
async def list_departments(db: DB, params: ListQuery, _u: CurrentUserDep):
    stmt = select(Department).options(*department_load_options())
    rows, meta = await paginate(db, stmt, Department, params, [Department.name])
    return Page(data=[DepartmentOut.model_validate(r) for r in rows], meta=meta)


@router.post("/departments", response_model=DepartmentOut, status_code=201)
async def create_department(body: DepartmentIn, db: DB, _u: CurrentUserDep):
    await validate_refs(db, [("headId", Employee, body.head_id)])
    dep = Department(**body.model_dump())
    db.add(dep)
    await db.flush()
    await db.commit()
    return await get_or_404(db, Department, dep.id, department_load_options(), populate=True)


@router.get("/departments/{departmentId}", response_model=DepartmentOut)
async def get_department(departmentId: str, db: DB, _u: CurrentUserDep):
    return await get_or_404(db, Department, departmentId, department_load_options(), "Department")


@router.patch("/departments/{departmentId}", response_model=DepartmentOut)
async def update_department(departmentId: str, body: DepartmentPatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    dep = await get_or_404(db, Department, departmentId, department_load_options(), "Department")
    patch = body.model_dump(exclude_unset=True)
    await validate_refs(db, [("headId", Employee, patch.get("head_id"))])
    apply_patch(dep, patch)
    await db.commit()
    return await get_or_404(db, Department, departmentId, department_load_options(), populate=True)


@router.delete("/departments/{departmentId}", status_code=204)
async def delete_department(departmentId: str, db: DB, _u: CurrentUserDep):
    dep = await get_or_404(db, Department, departmentId, label="Department")
    await db.delete(dep)
    await db.commit()
    return Response(status_code=204)


# ---- teams ----------------------------------------------------------------
@router.get("/teams", response_model=Page[TeamOut])
async def list_teams(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    department_id: str | None = Query(None, alias="departmentId"),
):
    stmt = select(Team).options(*team_load_options())
    if department_id:
        stmt = stmt.where(Team.department_id == department_id)
    rows, meta = await paginate(db, stmt, Team, params, [Team.name])
    return Page(data=[TeamOut.model_validate(r) for r in rows], meta=meta)


@router.post("/teams", response_model=TeamOut, status_code=201)
async def create_team(body: TeamIn, db: DB, _u: CurrentUserDep):
    await validate_refs(
        db, [("departmentId", Department, body.department_id), ("leadId", Employee, body.lead_id)]
    )
    team = Team(**body.model_dump())
    db.add(team)
    await db.flush()
    await db.commit()
    return await get_or_404(db, Team, team.id, team_load_options(), populate=True)


@router.get("/teams/{teamId}", response_model=TeamOut)
async def get_team(teamId: str, db: DB, _u: CurrentUserDep):
    return await get_or_404(db, Team, teamId, team_load_options(), "Team")


@router.patch("/teams/{teamId}", response_model=TeamOut)
async def update_team(teamId: str, body: TeamPatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    team = await get_or_404(db, Team, teamId, team_load_options(), "Team")
    patch = body.model_dump(exclude_unset=True)
    await validate_refs(
        db, [("departmentId", Department, patch.get("department_id")), ("leadId", Employee, patch.get("lead_id"))]
    )
    apply_patch(team, patch)
    await db.commit()
    return await get_or_404(db, Team, teamId, team_load_options(), populate=True)


@router.delete("/teams/{teamId}", status_code=204)
async def delete_team(teamId: str, db: DB, _u: CurrentUserDep):
    team = await get_or_404(db, Team, teamId, label="Team")
    await db.delete(team)
    await db.commit()
    return Response(status_code=204)
