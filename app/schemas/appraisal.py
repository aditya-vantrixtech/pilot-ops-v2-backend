from datetime import date as Date
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.common import BaseOut, CamelModel, Ref, iso_date_only

CycleType = Literal["quarterly", "half_yearly", "yearly"]
CycleStatus = Literal["draft", "open", "closed", "released"]
GoalKind = Literal["kpi", "goal"]
GoalStatus = Literal["proposed", "approved", "in_progress", "completed", "cancelled"]
# Statuses a PATCH may set. `proposed`/`approved` only change through create / `POST .../approve`.
GoalPatchStatus = Literal["in_progress", "completed", "cancelled"]


def _clean_text(v: str | None) -> str | None:
    """Trim; blank means "none"."""
    if v is None:
        return None
    v = v.strip()
    return v or None


def _required_text(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.strip()
    if not v:
        raise ValueError("must not be blank")
    return v


# ---- cycles -----------------------------------------------------------------------
class CycleIn(CamelModel):
    name: str = Field(max_length=150)
    type: CycleType
    period_start: Date
    period_end: Date
    self_due: Date
    manager_due: Date

    _dates = field_validator("period_start", "period_end", "self_due", "manager_due", mode="before")(
        iso_date_only
    )
    _name = field_validator("name")(_required_text)


class CyclePatch(CamelModel):
    """Only fields that are sent change; nothing can be null. What is editable depends on status."""

    name: str | None = Field(None, max_length=150)
    type: CycleType | None = None
    period_start: Date | None = None
    period_end: Date | None = None
    self_due: Date | None = None
    manager_due: Date | None = None

    _dates = field_validator("period_start", "period_end", "self_due", "manager_due", mode="before")(
        iso_date_only
    )
    _name = field_validator("name")(_required_text)


class CycleOut(BaseOut):
    name: str
    type: CycleType
    period_start: Date
    period_end: Date
    self_due: Date
    manager_due: Date
    status: CycleStatus
    launched_at: datetime | None
    closed_at: datetime | None
    released_at: datetime | None
    appraisal_count: int


class LaunchOut(CamelModel):
    cycle: CycleOut
    created: int
    # Employees with no manager: HR has to review them.
    without_manager: list[Ref]


# ---- goals ------------------------------------------------------------------------
class GoalIn(CamelModel):
    """`employeeId` defaults to the caller. Goals created for yourself start as `proposed`."""

    employee_id: str | None = None
    cycle_id: str | None = None
    kind: GoalKind
    title: str = Field(max_length=200)
    description: str | None = Field(None, max_length=2000)
    target_value: float | None = Field(None, gt=0, allow_inf_nan=False)
    unit: str | None = Field(None, max_length=40)
    weight: int = Field(0, strict=True, ge=0, le=100)
    due_date: Date | None = None

    _due = field_validator("due_date", mode="before")(iso_date_only)
    _title = field_validator("title")(_required_text)
    _text = field_validator("description", "unit")(_clean_text)


class GoalPatch(CamelModel):
    """Only fields that are sent change. `description`, `unit`, `targetValue`, `dueDate`, `cycleId`
    may be null (clears them); the rest may not."""

    cycle_id: str | None = None
    kind: GoalKind | None = None
    title: str | None = Field(None, max_length=200)
    description: str | None = Field(None, max_length=2000)
    target_value: float | None = Field(None, gt=0, allow_inf_nan=False)
    unit: str | None = Field(None, max_length=40)
    weight: int | None = Field(None, strict=True, ge=0, le=100)
    due_date: Date | None = None
    status: GoalPatchStatus | None = None

    _due = field_validator("due_date", mode="before")(iso_date_only)
    _title = field_validator("title")(_required_text)
    _text = field_validator("description", "unit")(_clean_text)


class GoalUpdateIn(CamelModel):
    """Log progress. Send `value` (the new current value) for a goal with a target, otherwise
    `progress` (0-100). `note` alone is allowed."""

    value: float | None = Field(None, ge=0, allow_inf_nan=False)
    progress: int | None = Field(None, strict=True, ge=0, le=100)
    note: str | None = Field(None, max_length=1000)

    _note = field_validator("note")(_clean_text)


class GoalUpdateOut(CamelModel):
    id: str
    goal_id: str
    value: float | None
    progress: int
    note: str | None
    created_by: Ref | None
    created_at: datetime


class GoalOut(BaseOut):
    employee_id: str
    employee: Ref
    cycle_id: str | None
    cycle: Ref | None
    kind: GoalKind
    title: str
    description: str | None
    target_value: float | None
    current_value: float
    unit: str | None
    weight: int
    due_date: Date | None
    status: GoalStatus
    progress: int
    created_by: str | None
    approved_by: str | None
    approved_at: datetime | None


# ---- appraisals (self-assessment, manager evaluation, rating) -----------------------------
AppraisalStatus = Literal["pending_self", "self_submitted", "manager_submitted", "finalized"]


class CycleBrief(CamelModel):
    id: str
    name: str
    type: CycleType
    period_start: Date
    period_end: Date
    self_due: Date
    manager_due: Date
    status: CycleStatus


class ItemOut(CamelModel):
    id: str
    goal_id: str | None
    title: str
    weight: int
    self_score: int | None
    self_comment: str | None
    manager_score: int | None
    manager_comment: str | None


class ActionsOut(CamelModel):
    """What the caller may do right now, so the UI never has to re-derive the rules."""

    edit_self: bool
    submit_self: bool
    edit_manager: bool
    submit_manager: bool
    finalize: bool
    reopen: bool


class AppraisalListOut(BaseOut):
    cycle_id: str
    cycle: CycleBrief
    employee_id: str
    employee: Ref
    manager_id: str | None
    manager: Ref | None
    department: Ref | None
    status: AppraisalStatus
    self_submitted_at: datetime | None
    manager_submitted_at: datetime | None
    finalized_at: datetime | None
    # Hidden (null) from the employee until the cycle is released and the appraisal finalized.
    overall_rating: float | None
    rating_label: str | None


class AppraisalOut(AppraisalListOut):
    self_summary: str | None
    manager_summary: str | None
    # Manager / HR only: the weighted average of the scores, and the manager's own number + reason.
    computed_rating: float | None
    override_rating: float | None
    override_reason: str | None
    items: list[ItemOut]
    actions: ActionsOut


class ItemScoreIn(CamelModel):
    """Send `score` / `comment` only for what changes; `null` clears it."""

    id: str
    score: int | None = Field(None, strict=True, ge=1, le=5)
    comment: str | None = Field(None, max_length=2000)

    _comment = field_validator("comment")(_clean_text)


class SelfAssessmentIn(CamelModel):
    summary: str | None = Field(None, max_length=4000)
    items: list[ItemScoreIn] = []

    _summary = field_validator("summary")(_clean_text)


class ManagerEvaluationIn(SelfAssessmentIn):
    """`overrideRating` replaces the computed rating; it needs an `overrideReason` at submit."""

    override_rating: float | None = Field(None, ge=1, le=5, allow_inf_nan=False)
    override_reason: str | None = Field(None, max_length=1000)

    _reason = field_validator("override_reason")(_clean_text)

    @field_validator("override_rating")
    @classmethod
    def _one_decimal(cls, v: float | None) -> float | None:
        from app.services.ratings import round_rating

        return None if v is None else round_rating(v)
