from datetime import UTC, datetime

from sqlalchemy import and_, case, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ticket import SlaPolicy, Ticket

# Fallback when sla_policies has no row for a priority (the migration seeds these).
DEFAULT_SLA_HOURS = {"High": 4, "Medium": 8, "Low": 24}
DONE_STATUSES = ("Resolved", "Closed")
SLA_STATUSES = ("Within SLA", "Breached", "Completed")


async def sla_hours(db: AsyncSession, priority: str) -> int:
    hours = await db.scalar(select(SlaPolicy.hours).where(SlaPolicy.priority == priority))
    return hours if hours is not None else DEFAULT_SLA_HOURS[priority]


def sla_status(status: str, due_at: datetime, now: datetime | None = None) -> str:
    if status in DONE_STATUSES:
        return "Completed"
    return "Breached" if (now or datetime.now(UTC)) > due_at else "Within SLA"


def sla_status_expr(now: datetime):
    """SQL equivalent of sla_status(), for filtering and grouping."""
    return case(
        (Ticket.status.in_(DONE_STATUSES), literal("Completed")),
        (and_(Ticket.due_at < now), literal("Breached")),
        else_=literal("Within SLA"),
    )
