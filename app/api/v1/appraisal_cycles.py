from dataclasses import dataclass
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from pydantic.alias_generators import to_camel
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DB, ListParams, paginate, require_permission
from app.api.helpers import apply_patch, commit_unique, field_error, get_or_404
from app.core.audit import audit
from app.core.errors import AppError
from app.models.appraisal import Appraisal, AppraisalCycle
from app.models.employee import Employee
from app.schemas.appraisal import CycleIn, CycleOut, CyclePatch, LaunchOut
from app.schemas.common import Page, Ref
from app.services.appraisal_items import items_for, scorable_goals_stmt

# HR-level routes: each declares its own permission (GET view, POST create, PATCH/transitions edit,
# DELETE delete). Employee/manager self-service lives in goals.py and (later) appraisals.py.
router = APIRouter(tags=["appraisals"])

LABEL = "Appraisal cycle"
_SORT = {"name", "type", "periodStart", "periodEnd", "selfDue", "managerDue", "status", "createdAt"}
# Employees who take part in a launched cycle (new joiners / leavers / inactive people do not).
ELIGIBLE_STATUSES = ("active", "probation")
# Once launched, the period and type are frozen; deadlines and the name can still move.
_FROZEN_WHEN_OPEN = ("type", "period_start", "period_end")
_NAME_TAKEN = "A cycle with this name already exists"


@dataclass
class CycleListParams(ListParams):
    sort: str = Query("-periodStart")


async def _counts(db: AsyncSession, ids: list[str]) -> dict[str, int]:
    if not ids:
        return {}
    rows = await db.execute(
        select(Appraisal.cycle_id, func.count())
        .where(Appraisal.cycle_id.in_(ids))
        .group_by(Appraisal.cycle_id)
    )
    return dict(rows.all())


def _out(cycle: AppraisalCycle, counts: dict[str, int]) -> CycleOut:
    cycle.appraisal_count = counts.get(cycle.id, 0)  # transient, read by CycleOut
    return CycleOut.model_validate(cycle)


async def _out_one(db: AsyncSession, cycle_id: str) -> CycleOut:
    cycle = await get_or_404(db, AppraisalCycle, cycle_id, label=LABEL, populate=True)
    return _out(cycle, await _counts(db, [cycle_id]))


def _check_dates(start: date, end: date, self_due: date, manager_due: date) -> None:
    errors: dict[str, str] = {}
    if end <= start:
        errors["periodEnd"] = "Must be after periodStart"
    if self_due < start:
        errors["selfDue"] = "Cannot be before the period starts"
    if manager_due < self_due:
        errors["managerDue"] = "Cannot be before selfDue"
    if errors:
        raise AppError(422, "Validation failed", code="validation_error", fields=errors)


async def _check_overlap(
    db: AsyncSession, type_: str, start: date, end: date, exclude_id: str | None = None
) -> None:
    stmt = select(AppraisalCycle.name).where(
        AppraisalCycle.type == type_,
        AppraisalCycle.period_start <= end,
        AppraisalCycle.period_end >= start,
    )
    if exclude_id:
        stmt = stmt.where(AppraisalCycle.id != exclude_id)
    other = (await db.execute(stmt.limit(1))).scalar_one_or_none()
    if other is not None:
        raise field_error("periodStart", f"Overlaps the {type_.replace('_', '-')} cycle '{other}'")


async def _check_name_free(db: AsyncSession, name: str, exclude_id: str | None = None) -> None:
    stmt = select(AppraisalCycle.id).where(func.lower(AppraisalCycle.name) == name.lower())
    if exclude_id:
        stmt = stmt.where(AppraisalCycle.id != exclude_id)
    if (await db.execute(stmt)).first():
        raise field_error("name", _NAME_TAKEN)


# ---- CRUD -------------------------------------------------------------------------
@router.get(
    "/appraisal-cycles",
    response_model=Page[CycleOut],
    dependencies=[Depends(require_permission("appraisals:view"))],
)
async def list_cycles(
    db: DB,
    params: Annotated[CycleListParams, Depends()],
    status: str | None = Query(None, pattern="^(draft|open|closed|released)$"),
    type: str | None = Query(None, pattern="^(quarterly|half_yearly|yearly)$"),
):
    stmt = select(AppraisalCycle)
    if status:
        stmt = stmt.where(AppraisalCycle.status == status)
    if type:
        stmt = stmt.where(AppraisalCycle.type == type)
    rows, meta = await paginate(db, stmt, AppraisalCycle, params, [AppraisalCycle.name], _SORT)
    counts = await _counts(db, [r.id for r in rows])
    return Page(data=[_out(r, counts) for r in rows], meta=meta)


@router.get(
    "/appraisal-cycles/{cycleId}",
    response_model=CycleOut,
    dependencies=[Depends(require_permission("appraisals:view"))],
)
async def get_cycle(cycleId: str, db: DB):
    return await _out_one(db, cycleId)


@router.post("/appraisal-cycles", response_model=CycleOut, status_code=201)
async def create_cycle(
    body: CycleIn, db: DB, actor=Depends(require_permission("appraisals:create"))
):
    """Create a draft cycle. Cycles of the same type cannot overlap; names are unique."""
    _check_dates(body.period_start, body.period_end, body.self_due, body.manager_due)
    await _check_name_free(db, body.name)
    await _check_overlap(db, body.type, body.period_start, body.period_end)
    cycle = AppraisalCycle(**body.model_dump(), status="draft")
    db.add(cycle)
    await commit_unique(db, "uq_appraisal_cycles_name_lower", "name", _NAME_TAKEN)
    audit("appraisal_cycle_created", actor=actor.id, cycle=cycle.id)
    return await _out_one(db, cycle.id)


@router.patch("/appraisal-cycles/{cycleId}", response_model=CycleOut)
async def update_cycle(
    cycleId: str, body: CyclePatch, db: DB, actor=Depends(require_permission("appraisals:edit"))
):
    """Draft: everything is editable. Open: only `name`, `selfDue`, `managerDue` (type and period
    are frozen once launched). Closed / released: nothing (409 `cycle_locked`)."""
    cycle = await get_or_404(db, AppraisalCycle, cycleId, label=LABEL)
    if cycle.status in ("closed", "released"):
        raise AppError(409, f"A {cycle.status} cycle cannot be edited", code="cycle_locked")
    patch = body.model_dump(exclude_unset=True)
    nulls = {to_camel(k): "cannot be null" for k, v in patch.items() if v is None}
    if nulls:
        raise AppError(422, "Validation failed", code="validation_error", fields=nulls)
    if cycle.status == "open":
        frozen = {
            to_camel(k): "Cannot be changed after the cycle is launched"
            for k in _FROZEN_WHEN_OPEN
            if k in patch and patch[k] != getattr(cycle, k)
        }
        if frozen:
            raise AppError(422, "Validation failed", code="validation_error", fields=frozen)

    merged = {k: patch.get(k, getattr(cycle, k)) for k in
              ("type", "period_start", "period_end", "self_due", "manager_due")}
    _check_dates(merged["period_start"], merged["period_end"], merged["self_due"], merged["manager_due"])
    if "name" in patch and patch["name"].lower() != cycle.name.lower():
        await _check_name_free(db, patch["name"], cycle.id)
    if any(k in patch for k in ("type", "period_start", "period_end")):
        await _check_overlap(db, merged["type"], merged["period_start"], merged["period_end"], cycle.id)
    apply_patch(cycle, patch)
    await commit_unique(db, "uq_appraisal_cycles_name_lower", "name", _NAME_TAKEN)
    audit("appraisal_cycle_updated", actor=actor.id, cycle=cycleId, changed=",".join(patch))
    return await _out_one(db, cycleId)


@router.delete("/appraisal-cycles/{cycleId}", status_code=204)
async def delete_cycle(
    cycleId: str, db: DB, actor=Depends(require_permission("appraisals:delete"))
):
    """Only a draft cycle can be deleted. Goals linked to it are kept (and unlinked)."""
    cycle = await get_or_404(db, AppraisalCycle, cycleId, label=LABEL)
    refuse = AppError(409, "Only a draft cycle can be deleted", code="cycle_not_draft")
    if cycle.status != "draft":
        raise refuse
    res = await db.execute(
        delete(AppraisalCycle).where(AppraisalCycle.id == cycleId, AppraisalCycle.status == "draft")
    )
    if res.rowcount == 0:  # launched between the check and here
        raise refuse
    await db.commit()
    audit("appraisal_cycle_deleted", actor=actor.id, cycle=cycleId, name=cycle.name)
    return Response(status_code=204)


# ---- state machine: draft -> open -> closed -> released -------------------------------
async def _claim(db: AsyncSession, cycle_id: str, frm: str, to: str, stamp: str, verb: str):
    """Atomically move frm -> to. The UPDATE takes the row lock, so of two concurrent requests
    exactly one wins and the other gets 409."""
    cycle = await get_or_404(db, AppraisalCycle, cycle_id, label=LABEL)
    res = await db.execute(
        update(AppraisalCycle)
        .where(AppraisalCycle.id == cycle_id, AppraisalCycle.status == frm)
        .values(status=to, **{stamp: func.now()})
    )
    if res.rowcount == 0:
        raise AppError(
            409, f"Only a {frm} cycle can be {verb}; this one is {cycle.status}",
            code="invalid_transition",
        )
    return cycle


@router.post("/appraisal-cycles/{cycleId}/launch", response_model=LaunchOut)
async def launch_cycle(
    cycleId: str, db: DB, actor=Depends(require_permission("appraisals:create"))
):
    """draft -> open. Creates one appraisal per eligible employee (status active or probation,
    joined on/before `periodEnd`, not left before `periodStart`), snapshotting their manager and
    department. Employees with no manager are listed in `withoutManager` for HR to review."""
    cycle = await _claim(db, cycleId, "draft", "open", "launched_at", "launched")
    people = (
        await db.execute(
            select(Employee).where(
                Employee.status.in_(ELIGIBLE_STATUSES),
                Employee.join_date <= cycle.period_end,
                or_(Employee.exit_date.is_(None), Employee.exit_date >= cycle.period_start),
            )
        )
    ).scalars().all()
    if not people:
        # nothing committed yet: the claim above is rolled back with the session
        raise AppError(
            422, "No eligible employees for this period", code="no_eligible_employees",
        )
    appraisals = [
        Appraisal(
            cycle_id=cycleId, employee_id=e.id, manager_id=e.manager_id, department_id=e.department_id
        )
        for e in people
    ]
    db.add_all(appraisals)
    await db.flush()
    goals_by_employee: dict[str, list] = {}
    for goal in (await db.execute(
        scorable_goals_stmt(cycleId, [e.id for e in people])
    )).scalars():
        goals_by_employee.setdefault(goal.employee_id, []).append(goal)
    for a in appraisals:
        db.add_all(items_for(a.id, goals_by_employee.get(a.employee_id, [])))
    await db.commit()
    audit("appraisal_cycle_launched", actor=actor.id, cycle=cycleId, appraisals=len(people))
    return LaunchOut(
        cycle=await _out_one(db, cycleId),
        created=len(people),
        without_manager=[Ref(id=e.id, name=e.name) for e in people if e.manager_id is None],
    )


@router.post("/appraisal-cycles/{cycleId}/close", response_model=CycleOut)
async def close_cycle(cycleId: str, db: DB, actor=Depends(require_permission("appraisals:edit"))):
    """open -> closed. Linked goals become read-only."""
    await _claim(db, cycleId, "open", "closed", "closed_at", "closed")
    await db.commit()
    audit("appraisal_cycle_closed", actor=actor.id, cycle=cycleId)
    return await _out_one(db, cycleId)


@router.post("/appraisal-cycles/{cycleId}/release", response_model=CycleOut)
async def release_cycle(
    cycleId: str,
    db: DB,
    actor=Depends(require_permission("appraisals:edit")),
    force: bool = Query(False),
):
    """closed -> released (final). Employees can then see their *finalized* appraisal, including the
    manager's scores and the overall rating; appraisals that are not finalized stay hidden from them.

    Refused with 409 `appraisals_pending` while any appraisal is not finalized, unless `force=true`.
    """
    cycle = await get_or_404(db, AppraisalCycle, cycleId, label=LABEL)
    if cycle.status == "closed" and not force:
        total, pending = (
            await db.execute(
                select(func.count(), func.count().filter(Appraisal.status != "finalized"))
                .where(Appraisal.cycle_id == cycleId)
            )
        ).one()
        if pending:
            raise AppError(
                409,
                f"{pending} of {total} appraisals are not finalized; finalize them or release with force=true",
                code="appraisals_pending",
            )
    await _claim(db, cycleId, "closed", "released", "released_at", "released")
    await db.commit()
    audit("appraisal_cycle_released", actor=actor.id, cycle=cycleId, forced=force or None)
    return await _out_one(db, cycleId)
