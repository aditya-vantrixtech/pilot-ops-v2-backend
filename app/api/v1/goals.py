from datetime import UTC, datetime

from fastapi import APIRouter, Query, Response
from pydantic.alias_generators import to_camel
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.api.deps import DB, CurrentUserDep, ListQuery, paginate
from app.api.helpers import actor_refs, apply_patch, field_error, get_or_404, validate_refs
from app.core.audit import audit
from app.core.errors import AppError, not_found
from app.models.appraisal import Appraisal, AppraisalCycle, Goal, GoalUpdate
from app.models.employee import Employee
from app.schemas.appraisal import GoalIn, GoalOut, GoalPatch, GoalUpdateIn, GoalUpdateOut
from app.schemas.common import CurrentUser, Page
from app.services.appraisal_access import Relation, employee_scope, relation

# Access is by relationship, not by permission key alone (see app/services/appraisal_access.py):
#   employee -> their own goals; manager -> direct reports' goals; HR -> `appraisals:*`.
# Goals the caller may not see are 404.
router = APIRouter(tags=["goals"])

_SORT = {"title", "kind", "status", "weight", "dueDate", "createdAt", "updatedAt"}
_LOCKED_APPRAISALS = ("manager_submitted", "finalized")
_SELF_AFTER_APPROVAL = {"in_progress", "completed"}
_SELF_EDITABLE_WHILE_PROPOSED = {
    "cycle_id", "kind", "title", "description", "target_value", "unit", "weight", "due_date",
}


def _load() -> list:
    return [joinedload(Goal.employee), joinedload(Goal.cycle)]


def _forbidden(message: str) -> AppError:
    return AppError(403, message, code="forbidden")


async def _goal(db: AsyncSession, goal_id: str, populate: bool = False) -> Goal:
    return await get_or_404(db, Goal, goal_id, _load(), "Goal", populate=populate)


async def _visible(db: AsyncSession, user: CurrentUser, goal: Goal) -> Relation:
    rel = await relation(db, user, goal.employee_id)
    if not rel.can_see:
        raise not_found("Goal")
    return rel


async def _ensure_unlocked(db: AsyncSession, goal: Goal) -> None:
    """Goals freeze when their cycle is closed or the appraisal reached manager sign-off."""
    if goal.cycle_id is None:
        return
    if goal.cycle.status in ("closed", "released"):
        raise AppError(409, f"The {goal.cycle.status} cycle has locked this goal", code="goal_locked")
    status = (
        await db.execute(
            select(Appraisal.status).where(
                Appraisal.cycle_id == goal.cycle_id, Appraisal.employee_id == goal.employee_id
            )
        )
    ).scalar_one_or_none()
    if status in _LOCKED_APPRAISALS:
        raise AppError(409, "The appraisal has been reviewed; this goal is locked", code="goal_locked")


async def _check_cycle(db: AsyncSession, cycle_id: str | None) -> None:
    if cycle_id is None:
        return
    status = (
        await db.execute(select(AppraisalCycle.status).where(AppraisalCycle.id == cycle_id))
    ).scalar_one_or_none()
    if status is None:
        raise field_error("cycleId", "Appraisal cycle not found")
    if status in ("closed", "released"):
        raise field_error("cycleId", f"The cycle is {status}; goals can no longer be added to it")


async def _check_weight(
    db: AsyncSession, employee_id: str, cycle_id: str | None, weight: int, exclude_id: str | None = None
) -> None:
    """Weights of an employee's (non-cancelled) goals inside one cycle add up to at most 100."""
    if cycle_id is None or weight == 0:
        return
    stmt = select(func.coalesce(func.sum(Goal.weight), 0)).where(
        Goal.employee_id == employee_id, Goal.cycle_id == cycle_id, Goal.status != "cancelled"
    )
    if exclude_id:
        stmt = stmt.where(Goal.id != exclude_id)
    used = (await db.execute(stmt)).scalar_one()
    if used + weight > 100:
        raise field_error(
            "weight", f"Weights in this cycle would total {used + weight}; the maximum is 100 "
            f"({used} already used)"
        )


def _check_kpi_target(kind: str, target: float | None) -> None:
    if kind == "kpi" and target is None:
        raise field_error("targetValue", "A KPI needs a target value")


# ---- reads ------------------------------------------------------------------------
@router.get("/goals", response_model=Page[GoalOut])
async def list_goals(
    db: DB,
    params: ListQuery,
    user: CurrentUserDep,
    employee_id: str | None = Query(None, alias="employeeId"),
    cycle_id: str | None = Query(None, alias="cycleId"),
    kind: str | None = Query(None, pattern="^(kpi|goal)$"),
    status: str | None = Query(None, pattern="^(proposed|approved|in_progress|completed|cancelled)$"),
):
    """Goals the caller may see: their own, their direct reports', or all with `appraisals:view`."""
    stmt = select(Goal).options(*_load())
    scope = employee_scope(user, Goal.employee_id)
    if scope is not None:
        stmt = stmt.where(scope)
    for column, value in ((Goal.employee_id, employee_id), (Goal.cycle_id, cycle_id),
                          (Goal.kind, kind), (Goal.status, status)):
        if value:
            stmt = stmt.where(column == value)
    rows, meta = await paginate(db, stmt, Goal, params, [Goal.title], _SORT)
    return Page(data=[GoalOut.model_validate(r) for r in rows], meta=meta)


@router.get("/employees/{employeeId}/goals", response_model=Page[GoalOut])
async def list_employee_goals(
    employeeId: str,
    db: DB,
    params: ListQuery,
    user: CurrentUserDep,
    cycle_id: str | None = Query(None, alias="cycleId"),
    status: str | None = Query(None, pattern="^(proposed|approved|in_progress|completed|cancelled)$"),
):
    rel = await relation(db, user, employeeId)
    exists = (await db.execute(select(Employee.id).where(Employee.id == employeeId))).first()
    if not exists or not rel.can_see:
        raise not_found("Employee")
    stmt = select(Goal).options(*_load()).where(Goal.employee_id == employeeId)
    if cycle_id:
        stmt = stmt.where(Goal.cycle_id == cycle_id)
    if status:
        stmt = stmt.where(Goal.status == status)
    rows, meta = await paginate(db, stmt, Goal, params, [Goal.title], _SORT)
    return Page(data=[GoalOut.model_validate(r) for r in rows], meta=meta)


@router.get("/goals/{goalId}", response_model=GoalOut)
async def get_goal(goalId: str, db: DB, user: CurrentUserDep):
    goal = await _goal(db, goalId)
    await _visible(db, user, goal)
    return goal


@router.get("/goals/{goalId}/updates", response_model=Page[GoalUpdateOut])
async def list_goal_updates(goalId: str, db: DB, params: ListQuery, user: CurrentUserDep):
    """Progress log, newest first."""
    goal = await _goal(db, goalId)
    await _visible(db, user, goal)
    rows, meta = await paginate(
        db, select(GoalUpdate).where(GoalUpdate.goal_id == goalId), GoalUpdate, params, None, {"createdAt"}
    )
    refs = await actor_refs(db, {r.created_by for r in rows if r.created_by})
    data = [
        GoalUpdateOut(
            id=r.id, goal_id=r.goal_id, value=r.value, progress=r.progress, note=r.note,
            created_by=refs.get(r.created_by) if r.created_by else None, created_at=r.created_at,
        )
        for r in rows
    ]
    return Page(data=data, meta=meta)


# ---- writes -----------------------------------------------------------------------
@router.post("/goals", response_model=GoalOut, status_code=201)
async def create_goal(body: GoalIn, db: DB, user: CurrentUserDep):
    """Create a goal / KPI.

    * for yourself (`employeeId` omitted or your own): starts `proposed`, a manager or HR approves it;
    * for a direct report (you are their manager) or anyone (`appraisals:create`): starts `approved`.
    """
    target = body.employee_id or user.employee_id
    if target is None:
        raise field_error("employeeId", "Required: your account is not linked to an employee")
    await validate_refs(db, [("employeeId", Employee, target)])
    rel = await relation(db, user, target)
    if rel.is_self:
        status = "proposed"
    elif rel.is_manager or rel.can("appraisals:create"):
        status = "approved"
    else:
        raise _forbidden("You can only add goals for yourself or your direct reports")
    _check_kpi_target(body.kind, body.target_value)
    await _check_cycle(db, body.cycle_id)
    await _check_weight(db, target, body.cycle_id, body.weight)

    goal = Goal(
        **body.model_dump(exclude={"employee_id"}), employee_id=target, status=status,
        created_by=user.id,
    )
    if status == "approved":
        goal.approved_by, goal.approved_at = user.id, datetime.now(UTC)
    db.add(goal)
    await db.commit()
    audit("goal_created", actor=user.id, goal=goal.id, employee=target, status=status)
    return await _goal(db, goal.id, populate=True)


@router.patch("/goals/{goalId}", response_model=GoalOut)
async def update_goal(goalId: str, body: GoalPatch, db: DB, user: CurrentUserDep):
    """Edit a goal.

    * manager of the employee / `appraisals:edit`: any field. `status` may be set to in_progress,
      completed or cancelled (a `proposed` goal must be approved first);
    * the employee: every field while the goal is `proposed` (and `status: cancelled` to withdraw it);
      afterwards only `status` in_progress / completed. Log progress with `POST /goals/{id}/updates`.
    Locked goals (closed cycle, or manager sign-off done) are 409 `goal_locked`.
    """
    goal = await _goal(db, goalId)
    rel = await _visible(db, user, goal)
    patch = body.model_dump(exclude_unset=True)

    if rel.privileged:
        if goal.status == "proposed" and patch.get("status") in _SELF_AFTER_APPROVAL:
            raise AppError(409, "Approve the goal before starting it", code="invalid_transition")
    elif rel.is_self:
        if goal.status == "proposed":
            bad = set(patch) - _SELF_EDITABLE_WHILE_PROPOSED - {"status"}
            if bad or patch.get("status", "cancelled") != "cancelled":
                raise _forbidden("A proposed goal can be edited or withdrawn, not started")
        elif set(patch) - {"status"} or patch.get("status") not in _SELF_AFTER_APPROVAL:
            raise _forbidden("Only your manager or HR can change this goal after approval")
    else:
        raise _forbidden("Only the employee's manager or HR can edit this goal")
    await _ensure_unlocked(db, goal)

    nulls = {
        to_camel(k): "cannot be null"
        for k, v in patch.items() if v is None and k in ("kind", "title", "weight", "status")
    }
    if nulls:
        raise AppError(422, "Validation failed", code="validation_error", fields=nulls)
    merged = {k: patch.get(k, getattr(goal, k))
              for k in ("kind", "target_value", "cycle_id", "weight", "status")}
    _check_kpi_target(merged["kind"], merged["target_value"])
    if "cycle_id" in patch and patch["cycle_id"] != goal.cycle_id:
        await _check_cycle(db, patch["cycle_id"])
    if merged["status"] != "cancelled" and any(
        k in patch for k in ("cycle_id", "weight", "status")
    ):
        await _check_weight(db, goal.employee_id, merged["cycle_id"], merged["weight"], goal.id)
    apply_patch(goal, patch)
    await db.commit()
    audit("goal_updated", actor=user.id, goal=goalId, changed=",".join(patch))
    return await _goal(db, goalId, populate=True)


@router.post("/goals/{goalId}/approve", response_model=GoalOut)
async def approve_goal(goalId: str, db: DB, user: CurrentUserDep):
    """proposed -> approved, by the employee's manager or `appraisals:edit`. Nobody approves their own goal."""
    goal = await _goal(db, goalId)
    rel = await _visible(db, user, goal)
    if rel.is_self:
        raise _forbidden("You cannot approve your own goal")
    if not rel.privileged:
        raise _forbidden("Only the employee's manager or HR can approve goals")
    await _ensure_unlocked(db, goal)
    res = await db.execute(
        update(Goal)
        .where(Goal.id == goalId, Goal.status == "proposed")
        .values(status="approved", approved_by=user.id, approved_at=datetime.now(UTC))
    )
    if res.rowcount == 0:
        raise AppError(409, f"Only a proposed goal can be approved; this one is {goal.status}",
                       code="invalid_transition")
    await db.commit()
    audit("goal_approved", actor=user.id, goal=goalId, employee=goal.employee_id)
    return await _goal(db, goalId, populate=True)


@router.post("/goals/{goalId}/updates", response_model=GoalUpdateOut, status_code=201)
async def add_goal_update(goalId: str, body: GoalUpdateIn, db: DB, user: CurrentUserDep):
    """Log progress on an approved / in-progress goal (employee, manager or `appraisals:edit`).

    Goals with a target take `value` (the new current value; progress is derived), others take
    `progress` 0-100. The first update moves an `approved` goal to `in_progress`.
    """
    goal = await _goal(db, goalId)
    rel = await _visible(db, user, goal)
    if not (rel.is_self or rel.privileged):
        raise _forbidden("Only the employee, their manager or HR can log progress")
    if goal.status not in ("approved", "in_progress"):
        raise AppError(409, f"Progress cannot be logged on a {goal.status} goal", code="invalid_transition")
    await _ensure_unlocked(db, goal)
    if body.value is None and body.progress is None and body.note is None:
        raise AppError(422, "Validation failed", code="validation_error",
                       fields={"_": "Send a value, a progress or a note"})
    if body.value is not None:
        if goal.target_value is None:
            raise field_error("value", "This goal has no target; send progress (0-100) instead")
        goal.current_value = body.value
    if body.progress is not None:
        if goal.target_value is not None:
            raise field_error("progress", "Progress is derived from value for goals with a target")
        goal.manual_progress = body.progress
    if goal.status == "approved":
        goal.status = "in_progress"
    entry = GoalUpdate(
        goal_id=goalId, value=body.value, progress=goal.progress, note=body.note, created_by=user.id
    )
    db.add(entry)
    await db.commit()
    audit("goal_progress_logged", actor=user.id, goal=goalId, progress=entry.progress)
    row = (await db.execute(select(GoalUpdate).where(GoalUpdate.id == entry.id))).scalar_one()
    refs = await actor_refs(db, {user.id})
    return GoalUpdateOut(
        id=row.id, goal_id=goalId, value=row.value, progress=row.progress, note=row.note,
        created_by=refs[user.id], created_at=row.created_at,
    )


@router.delete("/goals/{goalId}", status_code=204)
async def delete_goal(goalId: str, db: DB, user: CurrentUserDep):
    """Manager of the employee / `appraisals:delete`; the employee may delete their own `proposed` goal."""
    goal = await _goal(db, goalId)
    rel = await _visible(db, user, goal)
    allowed = (rel.is_self and goal.status == "proposed") or (
        not rel.is_self and (rel.is_manager or rel.can("appraisals:delete"))
    )
    if not allowed:
        raise _forbidden("You cannot delete this goal")
    await _ensure_unlocked(db, goal)
    await db.delete(goal)
    await db.commit()
    audit("goal_deleted", actor=user.id, goal=goalId, employee=goal.employee_id)
    return Response(status_code=204)
