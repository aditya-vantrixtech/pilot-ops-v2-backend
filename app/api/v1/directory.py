from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.api.deps import DB, CurrentUserDep, ListParams, paginate
from app.models.employee import Employee
from app.schemas.common import Page, Ref
from app.schemas.portal import CelebrationOut, DirectoryOut
from app.services.portal import next_occurrence_in, today

# Readable by every logged-in user: work contact details only, never personal ones.
router = APIRouter(tags=["portal"])

DIRECTORY_STATUSES = ("active", "probation", "onboarding")  # people who are here (or about to be)
CELEBRATION_STATUSES = ("active", "probation")
_SORT = {"firstName", "lastName", "title"}


@dataclass
class DirectoryParams(ListParams):
    sort: str = Query("firstName")


@router.get("/directory", response_model=Page[DirectoryOut])
async def directory(
    db: DB,
    params: Annotated[DirectoryParams, Depends()],
    _u: CurrentUserDep,
    department_id: str | None = Query(None, alias="departmentId"),
):
    """Colleague directory. `search` matches name, title and work email. Only work contact details
    are returned (no birthday, address, salary or status other than being employed)."""
    stmt = (
        select(Employee)
        .options(joinedload(Employee.department), joinedload(Employee.team), joinedload(Employee.manager))
        .where(Employee.status.in_(DIRECTORY_STATUSES))
    )
    if department_id:
        stmt = stmt.where(Employee.department_id == department_id)
    rows, meta = await paginate(
        db, stmt, Employee, params,
        [Employee.first_name + " " + Employee.last_name, Employee.title, Employee.email], _SORT,
    )
    return Page(
        data=[
            DirectoryOut(
                id=e.id, name=e.name, first_name=e.first_name, last_name=e.last_name, title=e.title,
                department=Ref(id=e.department.id, name=e.department.name),
                team=Ref(id=e.team.id, name=e.team.name),
                manager=Ref(id=e.manager.id, name=e.manager.name) if e.manager else None,
                email=e.email, phone=e.phone, location=e.location, work_mode=e.work_mode,
            )
            for e in rows
        ],
        meta=meta,
    )


@router.get("/celebrations", response_model=list[CelebrationOut])
async def celebrations(
    db: DB,
    _u: CurrentUserDep,
    range: str = Query("week", pattern="^(week|month)$"),
):
    """Birthdays and work anniversaries from today for 7 (`week`) or 30 (`month`) days, soonest
    first. A birthday shows day and month only; an anniversary shows the years of service (the
    work-anniversary date if set, otherwise the join date; first-year joiners are not listed)."""
    start = today()
    end = start + timedelta(days=6 if range == "week" else 29)
    people = (
        await db.execute(
            select(Employee)
            .options(joinedload(Employee.department))
            .where(Employee.status.in_(CELEBRATION_STATUSES))
        )
    ).scalars().all()
    out: list[CelebrationOut] = []
    for e in people:
        dept = Ref(id=e.department.id, name=e.department.name)
        if e.birthday and (d := next_occurrence_in(e.birthday, start, end)):
            out.append(CelebrationOut(employee_id=e.id, name=e.name, department=dept,
                                      kind="birthday", date=d, years=None))
        base = e.work_anniversary or e.join_date
        if (d := next_occurrence_in(base, start, end)) and d.year - base.year >= 1:
            out.append(CelebrationOut(employee_id=e.id, name=e.name, department=dept,
                                      kind="anniversary", date=d, years=d.year - base.year))
    out.sort(key=lambda c: (c.date, c.name.lower(), c.kind))
    return out
