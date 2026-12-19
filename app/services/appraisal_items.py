"""Appraisal items = what gets scored. One per goal/KPI the employee has in the cycle, as a snapshot
of its title and weight; an employee with no such goals gets a single general item
("Overall performance") so the process still has something to rate.

Items are created at launch and re-synced (idempotently) while the appraisal is still
`pending_self`; once the employee submits, they are frozen.
"""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.appraisal import Appraisal, AppraisalItem, Goal

# Goals that count: proposed ones were never agreed, cancelled ones no longer apply.
SCORABLE_GOAL_STATUSES = ("approved", "in_progress", "completed")
GENERAL_TITLE = "Overall performance"


def _goal_item(appraisal_id: str, goal: Goal, position: int) -> AppraisalItem:
    return AppraisalItem(
        appraisal_id=appraisal_id, goal_id=goal.id, title=goal.title, weight=goal.weight,
        position=position,
    )


def _general_item(appraisal_id: str) -> AppraisalItem:
    return AppraisalItem(
        appraisal_id=appraisal_id, is_general=True, title=GENERAL_TITLE, weight=100, position=0
    )


def items_for(appraisal_id: str, goals: Iterable[Goal]) -> list[AppraisalItem]:
    goals = list(goals)
    if not goals:
        return [_general_item(appraisal_id)]
    return [_goal_item(appraisal_id, g, i) for i, g in enumerate(goals)]


def scorable_goals_stmt(cycle_id: str, employee_ids: Iterable[str] | None = None):
    stmt = select(Goal).where(Goal.cycle_id == cycle_id, Goal.status.in_(SCORABLE_GOAL_STATUSES))
    if employee_ids is not None:
        stmt = stmt.where(Goal.employee_id.in_(list(employee_ids)))
    return stmt.order_by(Goal.created_at, Goal.id)


async def sync_items(db: AsyncSession, appraisal: Appraisal) -> None:
    """Make the items of a `pending_self` appraisal match the employee's goals in its cycle.

    The caller commits and reloads. Losing a race with a concurrent sync (unique violation) is
    fine: the other request created the same rows.
    """
    goals = list(
        (await db.execute(scorable_goals_stmt(appraisal.cycle_id).where(
            Goal.employee_id == appraisal.employee_id))).scalars()
    )
    wanted = {g.id: (i, g) for i, g in enumerate(goals)}
    items = list(
        (await db.execute(select(AppraisalItem).where(AppraisalItem.appraisal_id == appraisal.id))).scalars()
    )
    have: set[str] = set()
    for item in items:
        if item.is_general:
            if goals:
                await db.delete(item)
        elif item.goal_id in wanted:
            have.add(item.goal_id)
            position, goal = wanted[item.goal_id]
            item.title, item.weight, item.position = goal.title, goal.weight, position
        else:  # goal cancelled, deleted (goal_id became NULL) or moved to another cycle
            await db.delete(item)

    new = [_goal_item(appraisal.id, g, i) for i, g in enumerate(goals) if g.id not in have]
    if not goals and not any(i.is_general for i in items):
        new.append(_general_item(appraisal.id))
    try:
        async with db.begin_nested():
            db.add_all(new)
            await db.flush()
    except IntegrityError:
        pass
