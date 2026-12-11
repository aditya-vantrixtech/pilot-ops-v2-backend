from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import and_, func, select

from app.api.deps import DB, CurrentUserDep
from app.models.asset import Asset
from app.models.employee import Employee
from app.models.org import Department
from app.models.recruitment import Candidate, Interview, Job, Offer
from app.models.ticket import Ticket
from app.schemas.dashboard import (
    DashboardSummary,
    DepartmentCount,
    RecruitmentDashboard,
    RecruitmentStats,
    SourceCount,
)
from app.schemas.recruitment import CANDIDATE_STATUSES, StatusCount
from app.services.sla import DONE_STATUSES

router = APIRouter(tags=["dashboard"])

TICKET_STATUSES = ["Open", "In Progress", "Pending Approval", "Escalated", "Resolved", "Closed"]


async def _count(db, model, *where) -> int:
    return await db.scalar(select(func.count()).select_from(model).where(*where)) or 0


@router.get("/dashboard/summary", response_model=DashboardSummary)
async def summary(db: DB, _u: CurrentUserDep):
    now = datetime.now(UTC)
    open_ticket = Ticket.status.notin_(DONE_STATUSES)
    return DashboardSummary(
        employees=await _count(db, Employee, Employee.status != "inactive"),
        onboarding_employees=await _count(db, Employee, Employee.status == "onboarding"),
        offboarding_employees=await _count(db, Employee, Employee.status == "offboarding"),
        assets=await _count(db, Asset),
        assigned_assets=await _count(db, Asset, Asset.status == "Assigned"),
        available_assets=await _count(db, Asset, Asset.status == "Available"),
        open_tickets=await _count(db, Ticket, open_ticket),
        breached_tickets=await _count(db, Ticket, open_ticket, Ticket.due_at < now),
        open_jobs=await _count(db, Job, Job.status == "Open"),
        candidates=await _count(db, Candidate),
    )


@router.get("/dashboard/employee-distribution", response_model=list[DepartmentCount])
async def employee_distribution(db: DB, _u: CurrentUserDep):
    """Headcount (excluding inactive) per department, largest first; empty departments included."""
    n = func.count(Employee.id)
    rows = await db.execute(
        select(Department.id, Department.name, n)
        .outerjoin(
            Employee, and_(Employee.department_id == Department.id, Employee.status != "inactive")
        )
        .group_by(Department.id, Department.name)
        .order_by(n.desc(), func.lower(Department.name))
    )
    return [DepartmentCount(department_id=i, name=name, count=c) for i, name, c in rows.all()]


@router.get("/dashboard/ticket-status", response_model=list[StatusCount])
async def ticket_status(db: DB, _u: CurrentUserDep):
    rows = await db.execute(select(Ticket.status, func.count()).group_by(Ticket.status))
    counts = dict(rows.all())
    return [StatusCount(status=s, count=counts.get(s, 0)) for s in TICKET_STATUSES]


@router.get("/recruitment/dashboard", response_model=RecruitmentDashboard)
async def recruitment_dashboard(db: DB, _u: CurrentUserDep):
    pipeline = dict(
        (await db.execute(select(Candidate.status, func.count()).group_by(Candidate.status))).all()
    )
    src_n = func.count()
    sources = (
        await db.execute(
            select(Candidate.source, src_n).group_by(Candidate.source).order_by(src_n.desc(), Candidate.source)
        )
    ).all()
    merged: dict[str, int] = {}
    for source, count in sources:  # blank sources are reported together as "Unknown"
        label = source.strip() or "Unknown"
        merged[label] = merged.get(label, 0) + count
    return RecruitmentDashboard(
        stats=RecruitmentStats(
            open_jobs=await _count(db, Job, Job.status == "Open"),
            total_candidates=sum(pipeline.values()),
            interviews_scheduled=await _count(
                db, Interview, Interview.status.in_(["Scheduled", "Rescheduled"])
            ),
            offers_released=await _count(db, Offer, Offer.status == "Released"),
            joined=pipeline.get("Joined", 0),
        ),
        pipeline=[StatusCount(status=s, count=pipeline.get(s, 0)) for s in CANDIDATE_STATUSES],
        sources=[
            SourceCount(source=k, count=v)
            for k, v in sorted(merged.items(), key=lambda kv: (-kv[1], kv[0].lower()))
        ],
    )
