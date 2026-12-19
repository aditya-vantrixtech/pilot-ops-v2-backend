from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.api.deps import DB, CurrentUserDep, ListQuery, paginate, require_permission
from app.api.helpers import get_or_404
from app.core.audit import audit
from app.core.errors import AppError, not_found
from app.models.appraisal import Appraisal
from app.schemas.appraisal import (
    ActionsOut,
    AppraisalListOut,
    AppraisalOut,
    ItemScoreIn,
    ManagerEvaluationIn,
    SelfAssessmentIn,
)
from app.schemas.common import CurrentUser, Page
from app.services.appraisal_items import sync_items
from app.services.ratings import compute_overall, label_for

# Visibility and rules are by relationship to the appraisal (see `Viewer`), plus `appraisals:*`
# for HR. An appraisal the caller may not see is 404.
router = APIRouter(tags=["appraisals"])

LABEL = "Appraisal"
_SORT = {"status", "overallRating", "createdAt", "updatedAt", "selfSubmittedAt", "managerSubmittedAt"}
_STATUS_RE = "^(pending_self|self_submitted|manager_submitted|finalized)$"
_REOPEN_TO = {"manager_submitted": "self_submitted", "self_submitted": "pending_self"}


def today() -> date:
    """Deadline comparisons use the UTC date (a deadline day is inclusive)."""
    return datetime.now(UTC).date()


def _load_options(items: bool = True) -> list:
    opts = [joinedload(Appraisal.cycle), joinedload(Appraisal.employee),
            joinedload(Appraisal.manager), joinedload(Appraisal.department)]
    return opts + [selectinload(Appraisal.items)] if items else opts


def _forbidden(message: str) -> AppError:
    return AppError(403, message, code="forbidden")


# ---- who is looking ---------------------------------------------------------------------
@dataclass(frozen=True)
class Viewer:
    is_self: bool
    is_manager: bool  # the manager snapshotted at launch
    hr_view: bool
    hr_edit: bool

    @property
    def can_see(self) -> bool:
        return self.is_self or self.is_manager or self.hr_view

    @property
    def elevated(self) -> bool:
        """Sees the manager side and the internal rating details. Never for your own appraisal."""
        return not self.is_self and (self.is_manager or self.hr_view)

    @property
    def acts_as_manager(self) -> bool:
        return not self.is_self and (self.is_manager or self.hr_edit)

    @property
    def hr_admin(self) -> bool:
        return not self.is_self and self.hr_edit


def viewer_of(user: CurrentUser, a: Appraisal) -> Viewer:
    me = user.employee_id
    return Viewer(
        is_self=me is not None and me == a.employee_id,
        is_manager=me is not None and me == a.manager_id,
        hr_view="appraisals:view" in user.permissions,
        hr_edit="appraisals:edit" in user.permissions,
    )


# ---- rules: one place, used by the endpoints and by `actions` ----------------------------
def _self_edit_block(v: Viewer, a: Appraisal) -> AppError | None:
    if not v.is_self:
        return _forbidden("Only the employee can edit their self-assessment")
    if a.cycle.status != "open":
        return AppError(409, f"The cycle is {a.cycle.status}", code="cycle_not_open")
    if a.status != "pending_self":
        return AppError(409, "The self-assessment has already been submitted", code="invalid_transition")
    if today() > a.cycle.self_due:
        return AppError(409, f"The self-assessment deadline ({a.cycle.self_due}) has passed",
                        code="deadline_passed")
    return None


def _manager_edit_block(v: Viewer, a: Appraisal) -> AppError | None:
    if not v.acts_as_manager:
        return _forbidden("Only the employee's manager or HR can evaluate this appraisal")
    if a.cycle.status != "open":
        return AppError(409, f"The cycle is {a.cycle.status}", code="cycle_not_open")
    if a.status == "pending_self":
        if not v.hr_admin:  # HR may waive the self-assessment
            return AppError(409, "Waiting for the employee's self-assessment", code="invalid_transition")
    elif a.status != "self_submitted":
        return AppError(409, "The evaluation has already been submitted", code="invalid_transition")
    if not v.hr_admin and today() > a.cycle.manager_due:
        return AppError(409, f"The evaluation deadline ({a.cycle.manager_due}) has passed",
                        code="deadline_passed")
    return None


def _finalize_block(v: Viewer, a: Appraisal) -> AppError | None:
    if not v.hr_admin:
        return _forbidden("Only HR can finalize an appraisal")
    if a.cycle.status not in ("open", "closed"):
        return AppError(409, f"The cycle is {a.cycle.status}", code="cycle_not_open")
    if a.status != "manager_submitted":
        return AppError(409, f"Only a manager-submitted appraisal can be finalized; this one is {a.status}",
                        code="invalid_transition")
    return None


def _reopen_block(v: Viewer, a: Appraisal) -> AppError | None:
    if not v.hr_admin:
        return _forbidden("Only HR can reopen an appraisal")
    if a.cycle.status != "open":
        return AppError(409, f"The cycle is {a.cycle.status}", code="cycle_not_open")
    if a.status not in _REOPEN_TO:
        return AppError(409, f"A {a.status} appraisal cannot be reopened", code="invalid_transition")
    return None


# ---- presentation -----------------------------------------------------------------------
def _preview_rating(a: Appraisal) -> float | None:
    if a.computed_rating is not None:
        return a.computed_rating
    if a.items and all(i.manager_score is not None for i in a.items):
        return compute_overall((i.manager_score, i.weight) for i in a.items)
    return None


def _view(a: Appraisal, v: Viewer, detail: bool) -> dict[str, Any]:
    released = a.cycle.status == "released" and a.status == "finalized"
    see_result = v.elevated or (v.is_self and released)
    see_self = v.is_self or v.hr_view or (v.is_manager and a.status != "pending_self")
    overall = a.overall_rating if see_result else None
    out: dict[str, Any] = {
        "id": a.id, "created_at": a.created_at, "updated_at": a.updated_at,
        "cycle_id": a.cycle_id, "cycle": a.cycle,
        "employee_id": a.employee_id, "employee": a.employee,
        "manager_id": a.manager_id, "manager": a.manager, "department": a.department,
        "status": a.status, "self_submitted_at": a.self_submitted_at,
        "manager_submitted_at": a.manager_submitted_at, "finalized_at": a.finalized_at,
        "overall_rating": overall,
        "rating_label": label_for(overall) if overall is not None else None,
    }
    if detail:
        out |= {
            "self_summary": a.self_summary if see_self else None,
            "manager_summary": a.manager_summary if see_result else None,
            "computed_rating": _preview_rating(a) if v.elevated else None,
            "override_rating": a.override_rating if v.elevated else None,
            "override_reason": a.override_reason if v.elevated else None,
            "items": [
                {
                    "id": i.id, "goal_id": i.goal_id, "title": i.title, "weight": i.weight,
                    "self_score": i.self_score if see_self else None,
                    "self_comment": i.self_comment if see_self else None,
                    "manager_score": i.manager_score if see_result else None,
                    "manager_comment": i.manager_comment if see_result else None,
                }
                for i in a.items
            ],
            "actions": ActionsOut(
                edit_self=_self_edit_block(v, a) is None,
                submit_self=_self_edit_block(v, a) is None,
                edit_manager=_manager_edit_block(v, a) is None,
                submit_manager=_manager_edit_block(v, a) is None,
                finalize=_finalize_block(v, a) is None,
                reopen=_reopen_block(v, a) is None,
            ),
        }
    return out


def _detail(a: Appraisal, user: CurrentUser) -> AppraisalOut:
    return AppraisalOut.model_validate(_view(a, viewer_of(user, a), True))


async def _open(db: AsyncSession, user: CurrentUser, appraisal_id: str) -> tuple[Appraisal, Viewer]:
    """Load an appraisal the caller may see. While the employee is still writing, its items are
    first brought in line with their goals in the cycle."""
    a = await get_or_404(db, Appraisal, appraisal_id, _load_options(), LABEL)
    v = viewer_of(user, a)
    if not v.can_see:
        raise not_found(LABEL)
    if a.status == "pending_self" and a.cycle.status == "open":
        await sync_items(db, a)
        await db.commit()
        a = await get_or_404(db, Appraisal, appraisal_id, _load_options(), LABEL, populate=True)
    return a, v


async def _reload(db: AsyncSession, user: CurrentUser, appraisal_id: str) -> AppraisalOut:
    a = await get_or_404(db, Appraisal, appraisal_id, _load_options(), LABEL, populate=True)
    return _detail(a, user)


def _apply_scores(a: Appraisal, entries: list[ItemScoreIn], side: str) -> None:
    by_id = {i.id: i for i in a.items}
    ids = [e.id for e in entries]
    unknown = sorted(set(ids) - by_id.keys())
    if unknown:
        raise AppError(422, "Validation failed", code="validation_error",
                       fields={"items": f"Unknown item id(s): {', '.join(unknown)}"})
    if len(set(ids)) != len(ids):
        raise AppError(422, "Validation failed", code="validation_error",
                       fields={"items": "Each item may appear once"})
    for e in entries:
        item = by_id[e.id]
        if "score" in e.model_fields_set:
            setattr(item, f"{side}_score", e.score)
        if "comment" in e.model_fields_set:
            setattr(item, f"{side}_comment", e.comment)


def _invalid(**fields: str) -> AppError:
    return AppError(422, "Validation failed", code="validation_error", fields=fields)


# ---- lists --------------------------------------------------------------------------------
def _list_page(rows: list[Appraisal], user: CurrentUser, meta) -> Page[AppraisalListOut]:
    return Page(
        data=[AppraisalListOut.model_validate(_view(a, viewer_of(user, a), False)) for a in rows],
        meta=meta,
    )


def _no_employee() -> AppError:
    return _forbidden("Your account is not linked to an employee")


@router.get("/appraisals", response_model=Page[AppraisalListOut],
            dependencies=[Depends(require_permission("appraisals:view"))])
async def list_appraisals(
    db: DB,
    params: ListQuery,
    user: CurrentUserDep,
    cycle_id: str | None = Query(None, alias="cycleId"),
    status: str | None = Query(None, pattern=_STATUS_RE),
    employee_id: str | None = Query(None, alias="employeeId"),
    manager_id: str | None = Query(None, alias="managerId"),
    department_id: str | None = Query(None, alias="departmentId"),
):
    """All appraisals (HR, `appraisals:view`). Your own appears with the employee's restrictions."""
    stmt = select(Appraisal).options(*_load_options(items=False))
    for column, value in ((Appraisal.cycle_id, cycle_id), (Appraisal.status, status),
                          (Appraisal.employee_id, employee_id), (Appraisal.manager_id, manager_id),
                          (Appraisal.department_id, department_id)):
        if value:
            stmt = stmt.where(column == value)
    rows, meta = await paginate(db, stmt, Appraisal, params, None, _SORT)
    return _list_page(rows, user, meta)


@router.get("/appraisals/me", response_model=Page[AppraisalListOut])
async def my_appraisals(
    db: DB,
    params: ListQuery,
    user: CurrentUserDep,
    cycle_id: str | None = Query(None, alias="cycleId"),
    status: str | None = Query(None, pattern=_STATUS_RE),
):
    """The caller's own appraisals, newest first. Ratings stay hidden until the cycle is released."""
    if user.employee_id is None:
        raise _no_employee()
    stmt = select(Appraisal).options(*_load_options(items=False)).where(
        Appraisal.employee_id == user.employee_id)
    if cycle_id:
        stmt = stmt.where(Appraisal.cycle_id == cycle_id)
    if status:
        stmt = stmt.where(Appraisal.status == status)
    rows, meta = await paginate(db, stmt, Appraisal, params, None, _SORT)
    return _list_page(rows, user, meta)


@router.get("/appraisals/team", response_model=Page[AppraisalListOut])
async def team_appraisals(
    db: DB,
    params: ListQuery,
    user: CurrentUserDep,
    cycle_id: str | None = Query(None, alias="cycleId"),
    status: str | None = Query(None, pattern=_STATUS_RE),
):
    """Appraisals the caller reviews (the manager snapshotted at launch)."""
    if user.employee_id is None:
        raise _no_employee()
    stmt = select(Appraisal).options(*_load_options(items=False)).where(
        Appraisal.manager_id == user.employee_id)
    if cycle_id:
        stmt = stmt.where(Appraisal.cycle_id == cycle_id)
    if status:
        stmt = stmt.where(Appraisal.status == status)
    rows, meta = await paginate(db, stmt, Appraisal, params, None, _SORT)
    return _list_page(rows, user, meta)


@router.get("/appraisals/{appraisalId}", response_model=AppraisalOut)
async def get_appraisal(appraisalId: str, db: DB, user: CurrentUserDep):
    """Full appraisal with items and `actions` (what the caller can do now).

    Employee: own self-assessment always; the manager's scores, summary and the overall rating only
    once the cycle is released and the appraisal finalized. Manager: the self-assessment once it is
    submitted. HR (`appraisals:view`): everything, including `computedRating` / override details.
    """
    a, _ = await _open(db, user, appraisalId)
    return _detail(a, user)


# ---- phase 3: self-assessment ---------------------------------------------------------------
@router.put("/appraisals/{appraisalId}/self", response_model=AppraisalOut)
async def save_self_assessment(appraisalId: str, body: SelfAssessmentIn, db: DB, user: CurrentUserDep):
    """Save a draft (only what is sent changes). Employee only, while the cycle is open, the
    appraisal is `pending_self` and `selfDue` has not passed. Scores are whole numbers 1-5."""
    a, v = await _open(db, user, appraisalId)
    if (block := _self_edit_block(v, a)) is not None:
        raise block
    _apply_scores(a, body.items, "self")
    if "summary" in body.model_fields_set:
        a.self_summary = body.summary
    await db.commit()
    return await _reload(db, user, appraisalId)


@router.post("/appraisals/{appraisalId}/self/submit", response_model=AppraisalOut)
async def submit_self_assessment(appraisalId: str, db: DB, user: CurrentUserDep):
    """pending_self -> self_submitted. Needs a summary and a score on every item (422 lists what is
    missing). Submitting twice is harmless: the second call returns the appraisal unchanged."""
    a, v = await _open(db, user, appraisalId)
    if v.is_self and a.status == "self_submitted":
        return _detail(a, user)
    if (block := _self_edit_block(v, a)) is not None:
        raise block
    missing = sum(1 for i in a.items if i.self_score is None)
    errors = {}
    if not a.self_summary:
        errors["summary"] = "Write a summary before submitting"
    if missing:
        errors["items"] = f"{missing} item(s) still need a score"
    if errors:
        raise _invalid(**errors)
    res = await db.execute(
        update(Appraisal).where(Appraisal.id == appraisalId, Appraisal.status == "pending_self")
        .values(status="self_submitted", self_submitted_at=func.now())
    )
    if res.rowcount == 0:
        raise AppError(409, "The self-assessment has already been submitted", code="invalid_transition")
    await db.commit()
    audit("appraisal_self_submitted", actor=user.id, appraisal=appraisalId)
    return await _reload(db, user, appraisalId)


# ---- phase 4: manager evaluation + phase 5: rating -------------------------------------------
@router.put("/appraisals/{appraisalId}/manager", response_model=AppraisalOut)
async def save_manager_evaluation(
    appraisalId: str, body: ManagerEvaluationIn, db: DB, user: CurrentUserDep
):
    """Save a draft evaluation (only what is sent changes). The employee's manager, or HR
    (`appraisals:edit`) on their behalf, while the cycle is open and the employee has submitted
    (HR may waive that). `overrideRating` replaces the computed rating and needs `overrideReason`."""
    a, v = await _open(db, user, appraisalId)
    if (block := _manager_edit_block(v, a)) is not None:
        raise block
    _apply_scores(a, body.items, "manager")
    fields = body.model_fields_set
    if "summary" in fields:
        a.manager_summary = body.summary
    if "override_rating" in fields:
        a.override_rating = body.override_rating
    if "override_reason" in fields:
        a.override_reason = body.override_reason
    await db.commit()
    audit("appraisal_manager_saved", actor=user.id, appraisal=appraisalId,
          on_behalf=None if v.is_manager else True)
    return await _reload(db, user, appraisalId)


@router.post("/appraisals/{appraisalId}/manager/submit", response_model=AppraisalOut)
async def submit_manager_evaluation(appraisalId: str, db: DB, user: CurrentUserDep):
    """-> manager_submitted. Needs a summary and a score on every item. Computes the rating:
    `computedRating` is the weighted average of the scores (one decimal, half-up) and
    `overallRating` is the override if one was set, else the computed value. Idempotent."""
    a, v = await _open(db, user, appraisalId)
    if v.acts_as_manager and a.status == "manager_submitted":
        return _detail(a, user)
    if (block := _manager_edit_block(v, a)) is not None:
        raise block
    errors = {}
    if not a.manager_summary:
        errors["summary"] = "Write a summary before submitting"
    unscored = sum(1 for i in a.items if i.manager_score is None)
    if unscored:
        errors["items"] = f"{unscored} item(s) still need a score"
    if a.override_rating is not None and not a.override_reason:
        errors["overrideReason"] = "Explain why the rating is overridden"
    if a.override_reason and a.override_rating is None:
        errors["overrideRating"] = "Set an override rating, or clear the reason"
    if errors:
        raise _invalid(**errors)
    computed = compute_overall((i.manager_score, i.weight) for i in a.items)
    overall = a.override_rating if a.override_rating is not None else computed
    res = await db.execute(
        update(Appraisal).where(Appraisal.id == appraisalId, Appraisal.status == a.status)
        .values(status="manager_submitted", manager_submitted_at=func.now(),
                computed_rating=computed, overall_rating=overall)
    )
    if res.rowcount == 0:
        raise AppError(409, "The appraisal changed; reload and try again", code="invalid_transition")
    await db.commit()
    audit("appraisal_manager_submitted", actor=user.id, appraisal=appraisalId, overall=overall,
          overridden=a.override_rating is not None or None, on_behalf=None if v.is_manager else True)
    return await _reload(db, user, appraisalId)


@router.post("/appraisals/{appraisalId}/finalize", response_model=AppraisalOut)
async def finalize_appraisal(appraisalId: str, db: DB, user: CurrentUserDep):
    """manager_submitted -> finalized (HR, `appraisals:edit`). Locks scores and the rating; the
    employee sees the result once the cycle is released."""
    a, v = await _open(db, user, appraisalId)
    if (block := _finalize_block(v, a)) is not None:
        raise block
    res = await db.execute(
        update(Appraisal).where(Appraisal.id == appraisalId, Appraisal.status == "manager_submitted")
        .values(status="finalized", finalized_at=func.now(), finalized_by=user.id)
    )
    if res.rowcount == 0:
        raise AppError(409, "The appraisal changed; reload and try again", code="invalid_transition")
    await db.commit()
    audit("appraisal_finalized", actor=user.id, appraisal=appraisalId, overall=a.overall_rating)
    return await _reload(db, user, appraisalId)


@router.post("/appraisals/{appraisalId}/reopen", response_model=AppraisalOut)
async def reopen_appraisal(appraisalId: str, db: DB, user: CurrentUserDep):
    """Step back one stage (HR, `appraisals:edit`, cycle open): manager_submitted -> self_submitted
    (clears the computed/overall rating; scores and override are kept as a draft) or
    self_submitted -> pending_self. A finalized appraisal cannot be reopened. If the employee's
    deadline has passed, extend `selfDue` on the cycle."""
    a, v = await _open(db, user, appraisalId)
    if (block := _reopen_block(v, a)) is not None:
        raise block
    target = _REOPEN_TO[a.status]
    values: dict[str, Any] = {"status": target}
    if a.status == "manager_submitted":
        values |= {"manager_submitted_at": None, "computed_rating": None, "overall_rating": None}
    else:
        values["self_submitted_at"] = None
    res = await db.execute(
        update(Appraisal).where(Appraisal.id == appraisalId, Appraisal.status == a.status).values(**values)
    )
    if res.rowcount == 0:
        raise AppError(409, "The appraisal changed; reload and try again", code="invalid_transition")
    await db.commit()
    audit("appraisal_reopened", actor=user.id, appraisal=appraisalId, to=target)
    return await _reload(db, user, appraisalId)
