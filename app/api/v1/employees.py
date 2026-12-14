from datetime import date, timedelta

from fastapi import APIRouter, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import apply_patch, get_or_404, validate_refs
from app.core.errors import AppError, not_found
from app.models.employee import (
    EmergencyContact,
    Employee,
    EmployeePermission,
    EmploymentHistory,
    OffboardingStep,
    OnboardingTask,
    Probation,
    employee_load_options,
)
from app.models.org import Department, Team
from app.models.skill import Skill
from app.schemas.common import Page, partial
from app.schemas.employee import (
    BirthdayOut,
    EmergencyContactIn,
    EmergencyContactOut,
    EmployeeIn,
    EmployeeOut,
    EmployeePatch,
    EmploymentHistoryIn,
    EmploymentHistoryOut,
    OffboardingStepIn,
    OffboardingStepOut,
    OffboardingStepPatch,
    OnboardingTaskIn,
    OnboardingTaskOut,
    OnboardingTaskPatch,
    PermissionItemIn,
    PermissionOut,
    ProbationIn,
    ProbationOut,
)

router = APIRouter(tags=["employees"])
ContactPatch = partial(EmergencyContactIn, "EmergencyContactPatch")
HistoryPatch = partial(EmploymentHistoryIn, "EmploymentHistoryPatch")


async def _load(db, employee_id: str, populate: bool = False) -> Employee:
    return await get_or_404(
        db, Employee, employee_id, employee_load_options(), "Employee", populate=populate
    )


async def _require_employee(db, employee_id: str) -> None:
    if await db.scalar(select(Employee.id).where(Employee.id == employee_id)) is None:
        raise not_found("Employee")


async def _skills(db, ids: list[str]) -> list[Skill]:
    if not ids:
        return []
    return list((await db.execute(select(Skill).where(Skill.id.in_(ids)))).scalars())


def _check_exit(join_date: date, exit_date: date | None) -> None:
    if exit_date and exit_date < join_date:
        raise AppError(422, "Validation failed", fields={"exitDate": "Exit date cannot be before the join date"})


# ---- employees ------------------------------------------------------------
async def list_employees_core(
    db,
    params: ListParams,
    department_id: str | None = None,
    team_id: str | None = None,
    manager_id: str | None = None,
    status: str | None = None,
) -> Page[EmployeeOut]:
    stmt = select(Employee).options(*employee_load_options())
    if department_id:
        stmt = stmt.where(Employee.department_id == department_id)
    if team_id:
        stmt = stmt.where(Employee.team_id == team_id)
    if manager_id:
        stmt = stmt.where(Employee.manager_id == manager_id)
    if status:
        stmt = stmt.where(Employee.status == status)
    search_cols = [
        Employee.first_name,
        Employee.last_name,
        Employee.email,
        Employee.employee_code,
        Employee.title,
    ]
    rows, meta = await paginate(db, stmt, Employee, params, search_cols)
    return Page(data=[EmployeeOut.model_validate(r) for r in rows], meta=meta)


@router.get("/employees", response_model=Page[EmployeeOut])
async def list_employees(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    department_id: str | None = Query(None, alias="departmentId"),
    team_id: str | None = Query(None, alias="teamId"),
    manager_id: str | None = Query(None, alias="managerId"),
    status: str | None = Query(None),
):
    return await list_employees_core(db, params, department_id=department_id, team_id=team_id, manager_id=manager_id, status=status)


# Declared before /employees/{employeeId} so "birthdays" is not read as an id.
@router.get("/employees/birthdays", response_model=list[BirthdayOut])
async def upcoming_birthdays(
    db: DB, _u: CurrentUserDep, days: int = Query(30, ge=1, le=366)
):
    today = date.today()
    horizon = today + timedelta(days=days)
    rows = (
        await db.execute(
            select(Employee).where(Employee.birthday.is_not(None), Employee.status != "inactive")
        )
    ).scalars()
    upcoming: list[tuple[date, Employee]] = []
    for e in rows:
        b = e.birthday
        try:
            nxt = b.replace(year=today.year)
        except ValueError:  # Feb 29 in a non-leap year
            nxt = date(today.year, 3, 1)
        if nxt < today:
            try:
                nxt = b.replace(year=today.year + 1)
            except ValueError:
                nxt = date(today.year + 1, 3, 1)
        if nxt <= horizon:
            upcoming.append((nxt, e))
    upcoming.sort(key=lambda t: t[0])
    return [
        BirthdayOut(id=e.id, name=e.name, birthday=e.birthday, department_id=e.department_id)
        for _, e in upcoming
    ]


@router.post("/employees", response_model=EmployeeOut, status_code=201)
async def create_employee(body: EmployeeIn, db: DB, _u: CurrentUserDep):
    await validate_refs(
        db,
        [
            ("departmentId", Department, body.department_id),
            ("teamId", Team, body.team_id),
            ("managerId", Employee, body.manager_id),
            ("skillIds", Skill, body.skill_ids),
        ],
    )
    _check_exit(body.join_date, body.exit_date)
    emp = Employee(**body.model_dump(exclude={"skill_ids"}))
    emp.skills = await _skills(db, body.skill_ids)
    db.add(emp)
    await db.flush()
    db.add(Probation(employee_id=emp.id, is_on_probation=body.status == "probation"))
    await db.commit()
    return await _load(db, emp.id, populate=True)


@router.get("/employees/{employeeId}", response_model=EmployeeOut)
async def get_employee(employeeId: str, db: DB, _u: CurrentUserDep):
    return await _load(db, employeeId)


@router.patch("/employees/{employeeId}", response_model=EmployeeOut)
async def update_employee(employeeId: str, body: EmployeePatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    emp = await _load(db, employeeId)
    patch = body.model_dump(exclude_unset=True)
    skill_ids = patch.pop("skill_ids", None)
    if patch.get("manager_id") == employeeId:
        raise AppError(422, "Validation failed", fields={"managerId": "Employee cannot manage themselves"})
    await validate_refs(
        db,
        [
            ("departmentId", Department, patch.get("department_id")),
            ("teamId", Team, patch.get("team_id")),
            ("managerId", Employee, patch.get("manager_id")),
            ("skillIds", Skill, skill_ids),
        ],
    )
    was_inactive = emp.status == "inactive"
    apply_patch(emp, patch)
    new_status = patch.get("status")
    if "exit_date" not in patch and new_status is not None:
        if new_status == "inactive" and not was_inactive:
            emp.exit_date = date.today()
        elif new_status != "inactive" and was_inactive:
            emp.exit_date = None  # reactivated
    _check_exit(emp.join_date, emp.exit_date)
    if skill_ids is not None:
        emp.skills = await _skills(db, skill_ids)
    await db.commit()
    return await _load(db, employeeId, populate=True)


@router.delete("/employees/{employeeId}", status_code=204)
async def delete_employee(employeeId: str, db: DB, _u: CurrentUserDep):
    """Soft delete: the employee is kept (documents, history, references) and set inactive."""
    emp = await get_or_404(db, Employee, employeeId, label="Employee")
    if emp.status != "inactive":
        emp.exit_date = date.today()
    emp.status = "inactive"
    await db.commit()
    return Response(status_code=204)


# ---- emergency contacts ---------------------------------------------------
async def _contact(db, employee_id: str, contact_id: str) -> EmergencyContact:
    c = (
        await db.execute(
            select(EmergencyContact).where(
                EmergencyContact.id == contact_id, EmergencyContact.employee_id == employee_id
            )
        )
    ).scalar_one_or_none()
    if c is None:
        raise not_found("Emergency contact")
    return c


@router.get("/employees/{employeeId}/emergency-contacts", response_model=list[EmergencyContactOut])
async def list_contacts(employeeId: str, db: DB, _u: CurrentUserDep):
    await _require_employee(db, employeeId)
    rows = await db.execute(
        select(EmergencyContact)
        .where(EmergencyContact.employee_id == employeeId)
        .order_by(EmergencyContact.created_at)
    )
    return list(rows.scalars())


@router.post(
    "/employees/{employeeId}/emergency-contacts", response_model=EmergencyContactOut, status_code=201
)
async def create_contact(employeeId: str, body: EmergencyContactIn, db: DB, _u: CurrentUserDep):
    await _require_employee(db, employeeId)
    c = EmergencyContact(employee_id=employeeId, **body.model_dump())
    db.add(c)
    await db.commit()
    return c


@router.patch(
    "/employees/{employeeId}/emergency-contacts/{contactId}", response_model=EmergencyContactOut
)
async def update_contact(
    employeeId: str, contactId: str, body: ContactPatch, db: DB, _u: CurrentUserDep  # type: ignore[valid-type]
):
    c = await _contact(db, employeeId, contactId)
    apply_patch(c, body.model_dump(exclude_unset=True))
    await db.commit()
    return c


@router.delete("/employees/{employeeId}/emergency-contacts/{contactId}", status_code=204)
async def delete_contact(employeeId: str, contactId: str, db: DB, _u: CurrentUserDep):
    await db.delete(await _contact(db, employeeId, contactId))
    await db.commit()
    return Response(status_code=204)


# ---- employment history ---------------------------------------------------
async def _history(db, employee_id: str, record_id: str, populate: bool = False) -> EmploymentHistory:
    stmt = (
        select(EmploymentHistory)
        .options(joinedload(EmploymentHistory.department))
        .where(EmploymentHistory.id == record_id, EmploymentHistory.employee_id == employee_id)
    )
    if populate:
        stmt = stmt.execution_options(populate_existing=True)
    r = (await db.execute(stmt)).unique().scalar_one_or_none()
    if r is None:
        raise not_found("Employment history record")
    return r


@router.get("/employees/{employeeId}/employment-history", response_model=list[EmploymentHistoryOut])
async def list_history(employeeId: str, db: DB, _u: CurrentUserDep):
    await _require_employee(db, employeeId)
    rows = await db.execute(
        select(EmploymentHistory)
        .options(joinedload(EmploymentHistory.department))
        .where(EmploymentHistory.employee_id == employeeId)
        .order_by(EmploymentHistory.start_date.desc())
    )
    return list(rows.unique().scalars())


@router.post(
    "/employees/{employeeId}/employment-history", response_model=EmploymentHistoryOut, status_code=201
)
async def create_history(employeeId: str, body: EmploymentHistoryIn, db: DB, _u: CurrentUserDep):
    await _require_employee(db, employeeId)
    await validate_refs(db, [("departmentId", Department, body.department_id)])
    r = EmploymentHistory(employee_id=employeeId, **body.model_dump())
    db.add(r)
    await db.flush()
    await db.commit()
    return await _history(db, employeeId, r.id, populate=True)


@router.patch(
    "/employees/{employeeId}/employment-history/{recordId}", response_model=EmploymentHistoryOut
)
async def update_history(
    employeeId: str, recordId: str, body: HistoryPatch, db: DB, _u: CurrentUserDep  # type: ignore[valid-type]
):
    r = await _history(db, employeeId, recordId)
    patch = body.model_dump(exclude_unset=True)
    await validate_refs(db, [("departmentId", Department, patch.get("department_id"))])
    apply_patch(r, patch)
    await db.commit()
    return await _history(db, employeeId, recordId, populate=True)


@router.delete("/employees/{employeeId}/employment-history/{recordId}", status_code=204)
async def delete_history(employeeId: str, recordId: str, db: DB, _u: CurrentUserDep):
    await db.delete(await _history(db, employeeId, recordId))
    await db.commit()
    return Response(status_code=204)


# ---- onboarding tasks -----------------------------------------------------
async def _task(db, employee_id: str, task_id: str, populate: bool = False) -> OnboardingTask:
    stmt = (
        select(OnboardingTask)
        .options(joinedload(OnboardingTask.assignee))
        .where(OnboardingTask.id == task_id, OnboardingTask.employee_id == employee_id)
    )
    if populate:
        stmt = stmt.execution_options(populate_existing=True)
    t = (await db.execute(stmt)).unique().scalar_one_or_none()
    if t is None:
        raise not_found("Onboarding task")
    return t


@router.post(
    "/employees/{employeeId}/onboarding-tasks", response_model=OnboardingTaskOut, status_code=201
)
async def create_task(employeeId: str, body: OnboardingTaskIn, db: DB, _u: CurrentUserDep):
    await _require_employee(db, employeeId)
    await validate_refs(db, [("assigneeId", Employee, body.assignee_id)])
    t = OnboardingTask(employee_id=employeeId, **body.model_dump())
    db.add(t)
    await db.flush()
    await db.commit()
    return await _task(db, employeeId, t.id, populate=True)


@router.patch(
    "/employees/{employeeId}/onboarding-tasks/{taskId}", response_model=OnboardingTaskOut
)
async def update_task(
    employeeId: str, taskId: str, body: OnboardingTaskPatch, db: DB, _u: CurrentUserDep
):
    t = await _task(db, employeeId, taskId)
    patch = body.model_dump(exclude_unset=True)
    await validate_refs(db, [("assigneeId", Employee, patch.get("assignee_id"))])
    apply_patch(t, patch)
    await db.commit()
    return await _task(db, employeeId, taskId, populate=True)


@router.delete("/employees/{employeeId}/onboarding-tasks/{taskId}", status_code=204)
async def delete_task(employeeId: str, taskId: str, db: DB, _u: CurrentUserDep):
    await db.delete(await _task(db, employeeId, taskId))
    await db.commit()
    return Response(status_code=204)


# ---- offboarding steps ----------------------------------------------------
async def _step(db, employee_id: str, step_id: str, populate: bool = False) -> OffboardingStep:
    stmt = (
        select(OffboardingStep)
        .options(joinedload(OffboardingStep.owner))
        .where(OffboardingStep.id == step_id, OffboardingStep.employee_id == employee_id)
    )
    if populate:
        stmt = stmt.execution_options(populate_existing=True)
    s = (await db.execute(stmt)).unique().scalar_one_or_none()
    if s is None:
        raise not_found("Offboarding step")
    return s


@router.post(
    "/employees/{employeeId}/offboarding-steps", response_model=OffboardingStepOut, status_code=201
)
async def create_step(employeeId: str, body: OffboardingStepIn, db: DB, _u: CurrentUserDep):
    await _require_employee(db, employeeId)
    await validate_refs(db, [("ownerId", Employee, body.owner_id)])
    s = OffboardingStep(employee_id=employeeId, **body.model_dump())
    db.add(s)
    await db.flush()
    await db.commit()
    return await _step(db, employeeId, s.id, populate=True)


@router.patch(
    "/employees/{employeeId}/offboarding-steps/{stepId}", response_model=OffboardingStepOut
)
async def update_step(
    employeeId: str, stepId: str, body: OffboardingStepPatch, db: DB, _u: CurrentUserDep
):
    s = await _step(db, employeeId, stepId)
    patch = body.model_dump(exclude_unset=True)
    await validate_refs(db, [("ownerId", Employee, patch.get("owner_id"))])
    apply_patch(s, patch)
    await db.commit()
    return await _step(db, employeeId, stepId, populate=True)


@router.delete("/employees/{employeeId}/offboarding-steps/{stepId}", status_code=204)
async def delete_step(employeeId: str, stepId: str, db: DB, _u: CurrentUserDep):
    await db.delete(await _step(db, employeeId, stepId))
    await db.commit()
    return Response(status_code=204)


# ---- permissions ----------------------------------------------------------
@router.put("/employees/{employeeId}/permissions", response_model=list[PermissionOut])
async def put_permissions(
    employeeId: str, body: list[PermissionItemIn], db: DB, _u: CurrentUserDep
):
    """Upsert. Known id -> update `granted` (and `name` if sent); otherwise create (needs `name`)."""
    await _require_employee(db, employeeId)
    existing = {
        p.id: p
        for p in (
            await db.execute(select(EmployeePermission).where(EmployeePermission.employee_id == employeeId))
        ).scalars()
    }
    errors: dict[str, str] = {}
    for i, item in enumerate(body):
        perm = existing.get(item.id) if item.id else None
        if perm is not None:
            perm.granted = item.granted
            if item.name:
                perm.name = item.name
        elif item.name:
            db.add(EmployeePermission(employee_id=employeeId, name=item.name, granted=item.granted))
        else:
            errors[f"[{i}].name"] = "required when id is missing or unknown"
    if errors:
        raise AppError(422, "Validation failed", fields=errors)
    await db.commit()
    rows = await db.execute(
        select(EmployeePermission)
        .where(EmployeePermission.employee_id == employeeId)
        .order_by(EmployeePermission.created_at, EmployeePermission.id)
    )
    return list(rows.scalars())


# ---- probation ------------------------------------------------------------
@router.put("/employees/{employeeId}/probation", response_model=ProbationOut)
async def put_probation(employeeId: str, body: ProbationIn, db: DB, _u: CurrentUserDep):
    await _require_employee(db, employeeId)
    p = (
        await db.execute(select(Probation).where(Probation.employee_id == employeeId))
    ).scalar_one_or_none()
    if p is None:
        p = Probation(employee_id=employeeId)
        db.add(p)
    for k, v in body.model_dump().items():
        setattr(p, k, v)
    await db.flush()
    await db.commit()
    return p
