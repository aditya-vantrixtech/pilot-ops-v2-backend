"""Recruitment analytics queries (client report, supply/demand)."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.api.deps import ListParams, paginate
from app.models.recruitment import Candidate, Client, Interview, Job
from app.schemas.analytics import (
    ClientReport,
    ClientReportRow,
    ClientReportSummary,
    InterviewScheduled,
    PhaseCount,
    SupplyDemand,
    SupplyDemandRow,
    SupplyDemandSummary,
)
from app.schemas.common import PageMeta, Ref

# (phase key, label, candidate status). Order = pipeline order.
PHASES: list[tuple[str, str, str]] = [
    ("applied", "Applied", "Applied"),
    ("shortlisted", "Shortlisted", "Screening"),
    ("l1", "L1 (Technical)", "Technical Round"),
    ("l2", "L2 (Manager)", "Manager Round"),
    ("l3", "L3 (HR)", "HR Round"),
    ("selected", "Selected", "Offer Released"),
    ("joined", "Joined", "Joined"),
    ("rejected", "Rejected", "Rejected"),
]
PHASE_KEYS = [p for p, _, _ in PHASES]
_BY_STATUS = {s: (p, label) for p, label, s in PHASES}
_STATUS_OF = {p: s for p, _, s in PHASES}

_CLIENT_REPORT_SORT = {"firstName", "lastName", "status", "source", "experience", "createdAt"}


def _candidate_filters(client_id: str, job_id: str | None, search: str | None) -> list[Any]:
    conds: list[Any] = [Job.client_id == client_id]
    if job_id:
        conds.append(Candidate.job_id == job_id)
    if search and search.strip():
        term = f"%{search.strip()}%"
        conds.append(
            or_(
                Candidate.first_name.ilike(term),
                Candidate.last_name.ilike(term),
                Candidate.email.ilike(term),
                Job.title.ilike(term),
            )
        )
    return conds


async def _next_interviews(db: AsyncSession, candidate_ids: list[str]) -> dict[str, InterviewScheduled]:
    if not candidate_ids:
        return {}
    rows = (
        await db.execute(
            select(Interview.candidate_id, Interview.round, Interview.scheduled_at, Interview.mode)
            .where(
                Interview.candidate_id.in_(candidate_ids),
                Interview.status.in_(["Scheduled", "Rescheduled"]),
                Interview.scheduled_at >= datetime.now(UTC),
            )
            .order_by(Interview.scheduled_at.desc())  # earliest wins: later rows are overwritten
        )
    ).all()
    return {
        cid: InterviewScheduled(round=rnd, scheduled_at=at, mode=mode) for cid, rnd, at, mode in rows
    }


async def client_report(
    db: AsyncSession,
    client: Client,
    job: Job | None,
    phase: str | None,
    params: ListParams,
) -> ClientReport:
    conds = _candidate_filters(client.id, job.id if job else None, params.search)

    # chip counts ignore the phase filter so the UI can show every phase while one is selected
    counts = dict(
        (
            await db.execute(
                select(Candidate.status, func.count())
                .join(Job, Candidate.job_id == Job.id)
                .where(*conds)
                .group_by(Candidate.status)
            )
        ).all()
    )
    summary = ClientReportSummary(
        total=sum(counts.values()),
        by_phase=[PhaseCount(phase=p, label=label, count=counts.get(s, 0)) for p, label, s in PHASES],
    )

    stmt: Select = (
        select(Candidate)
        .join(Job, Candidate.job_id == Job.id)
        .where(*conds)
        .options(joinedload(Candidate.job), joinedload(Candidate.recruiter))
    )
    if phase:
        stmt = stmt.where(Candidate.status == _STATUS_OF[phase])
    # search is already part of `conds`; do not apply it a second time
    page_params = ListParams(page=params.page, page_size=params.page_size, sort=params.sort, search=None)
    rows, meta = await paginate(db, stmt, Candidate, page_params, None, _CLIENT_REPORT_SORT)

    upcoming = await _next_interviews(db, [c.id for c in rows])
    data = []
    for c in rows:
        key, label = _BY_STATUS[c.status]
        data.append(
            ClientReportRow(
                candidate_id=c.id, candidate_name=c.name, job_id=c.job_id, position=c.job.title,
                phase=key, phase_label=label, status=c.status,
                interview_scheduled=upcoming.get(c.id),
                recruiter=Ref(id=c.recruiter_id, name=c.recruiter.name), source=c.source,
                applied_at=c.created_at,
            )
        )
    return ClientReport(
        client=Ref(id=client.id, name=client.name),
        job=Ref(id=job.id, name=job.title) if job else None,
        summary=summary, data=data, meta=meta,
    )


async def supply_demand(
    db: AsyncSession,
    client_id: str | None,
    job_status: str | None,
    params: ListParams,
) -> SupplyDemand:
    cand = (
        select(
            Candidate.job_id.label("job_id"),
            func.count().label("submitted"),
            func.count().filter(Candidate.status == "Offer Released").label("selected"),
            func.count().filter(Candidate.status == "Joined").label("joined"),
        )
        .group_by(Candidate.job_id)
        .subquery()
    )
    submitted = func.coalesce(cand.c.submitted, 0)
    selected = func.coalesce(cand.c.selected, 0)
    joined = func.coalesce(cand.c.joined, 0)
    gap = case((Job.vacancies > joined, Job.vacancies - joined), else_=0)

    base = select(Job.id).join(Client, Job.client_id == Client.id).outerjoin(cand, cand.c.job_id == Job.id)
    if client_id:
        base = base.where(Job.client_id == client_id)
    if job_status:
        base = base.where(Job.status == job_status)
    if params.search and params.search.strip():
        term = f"%{params.search.strip()}%"
        base = base.where(or_(Client.name.ilike(term), Job.title.ilike(term)))

    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar_one()
    totals = (
        await db.execute(
            base.with_only_columns(
                func.coalesce(func.sum(Job.vacancies), 0), func.coalesce(func.sum(submitted), 0),
                func.coalesce(func.sum(selected), 0), func.coalesce(func.sum(joined), 0),
                func.coalesce(func.sum(gap), 0),
            )
        )
    ).one()

    sortable = {
        "clientName": func.lower(Client.name), "requirementName": func.lower(Job.title),
        "positionsOpened": Job.vacancies, "candidatesSubmitted": submitted, "joined": joined,
        "openGap": gap, "jobStatus": Job.status,
    }
    order = []
    for key in [k.strip() for k in params.sort.split(",") if k.strip()]:
        col = sortable.get(key.lstrip("-+"))
        if col is not None:
            order.append(col.desc() if key.startswith("-") else col.asc())
    order = order or [sortable["clientName"].asc(), sortable["requirementName"].asc()]

    rows = (
        await db.execute(
            base.with_only_columns(
                Client.id, Client.name, Job.id, Job.title, Job.status, Job.vacancies,
                submitted, selected, joined, gap,
            )
            .order_by(*order, Job.id)
            .limit(params.page_size)
            .offset((params.page - 1) * params.page_size)
        )
    ).all()

    data = [
        SupplyDemandRow(
            client_id=cid, client_name=cname, job_id=jid, requirement_name=title, job_status=jstatus,
            positions_opened=vac, candidates_submitted=sub, selected=sel, joined=jn, open_gap=g,
            coverage=round(sub / vac, 2) if vac else None,
        )
        for cid, cname, jid, title, jstatus, vac, sub, sel, jn, g in rows
    ]
    return SupplyDemand(
        data=data,
        meta=PageMeta(page=params.page, page_size=params.page_size, total=total),
        summary=SupplyDemandSummary(
            positions_opened=totals[0], candidates_submitted=totals[1], selected=totals[2],
            joined=totals[3], open_gap=totals[4],
        ),
    )
