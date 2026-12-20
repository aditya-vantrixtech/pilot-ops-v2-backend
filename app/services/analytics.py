"""Recruitment analytics queries (client report, supply/demand, funnel, recruiters, sources, offers)."""

import statistics
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Date, Select, case, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.api.deps import ListParams, paginate
from app.models.employee import Employee
from app.models.recruitment import Candidate, Client, Interview, Job, Offer
from app.schemas.analytics import (
    ClientReport,
    ClientReportRow,
    ClientReportSummary,
    FunnelStage,
    HiringFunnel,
    InterviewScheduled,
    OfferAnalytics,
    OfferClientRow,
    OfferStatusCount,
    OfferSummary,
    PhaseCount,
    RecruiterPerformance,
    RecruiterPerformanceRow,
    RecruiterPerformanceSummary,
    SourceEffectiveness,
    SourceEffectivenessRow,
    SupplyDemand,
    SupplyDemandRow,
    SupplyDemandSummary,
    TimeToFill,
    TimeToFillRow,
    TimeToFillStats,
    TimeToFillSummary,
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
            # ties: client then requirement name (predictable), then id (total order across pages)
            .order_by(*order, sortable["clientName"].asc(), sortable["requirementName"].asc(), Job.id)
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


# ======================================================================================
# Pipeline-based reports (funnel, recruiter performance, source effectiveness)
#
# Candidates only store their *current* status (no stage history), so "reached stage N" is derived:
#   reached = max(rank of current status, rank of the furthest non-cancelled interview round)
# Rejected candidates therefore still count in the stages their interviews show they got to.
# ======================================================================================
_STATUS_RANK = {
    "Applied": 0, "Screening": 1, "Technical Round": 2, "Manager Round": 3, "HR Round": 4,
    "Offer Released": 5, "Joined": 6, "Rejected": 0,
}
_ROUND_RANK = {"Screening": 1, "Technical Round": 2, "Manager Round": 3, "HR Round": 4}
# funnel stages: (phase key, label, rank)
FUNNEL_STAGES = [
    ("applied", "Applied", 0), ("shortlisted", "Shortlisted", 1), ("l1", "L1 (Technical)", 2),
    ("l2", "L2 (Manager)", 3), ("l3", "L3 (HR)", 4), ("selected", "Selected", 5), ("joined", "Joined", 6),
]


@dataclass
class PipelineFilters:
    client_id: str | None = None
    job_id: str | None = None
    recruiter_id: str | None = None
    source: str | None = None
    date_from: date | None = None
    date_to: date | None = None  # inclusive; applies to the candidate's created date


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def _reached_expr(iv_rank):
    status_rank = case(_STATUS_RANK, value=Candidate.status, else_=0)
    return func.greatest(status_rank, func.coalesce(iv_rank, 0))


def _pipeline_stmt(f: PipelineFilters, cols_fn):
    """select(*cols_fn(reached, iv)) over candidates (joined to jobs) with the furthest-interview rank available."""
    round_rank = case(_ROUND_RANK, value=Interview.round, else_=0)
    iv = (
        select(Interview.candidate_id.label("cid"), func.max(round_rank).label("rank"),
               func.count().label("n"))
        .where(Interview.status != "Cancelled")
        .group_by(Interview.candidate_id)
        .subquery()
    )
    reached = _reached_expr(iv.c.rank)
    stmt = (
        select(*cols_fn(reached, iv))
        .select_from(Candidate)
        .join(Job, Candidate.job_id == Job.id)
        .outerjoin(iv, iv.c.cid == Candidate.id)
    )
    if f.client_id:
        stmt = stmt.where(Job.client_id == f.client_id)
    if f.job_id:
        stmt = stmt.where(Candidate.job_id == f.job_id)
    if f.recruiter_id:
        stmt = stmt.where(Candidate.recruiter_id == f.recruiter_id)
    if f.source is not None:
        stmt = stmt.where(func.coalesce(func.nullif(func.trim(Candidate.source), ""), "Unknown") == f.source)
    if f.date_from:
        stmt = stmt.where(cast(Candidate.created_at, Date) >= f.date_from)
    if f.date_to:
        stmt = stmt.where(cast(Candidate.created_at, Date) <= f.date_to)
    return stmt, reached, iv


def _counters(reached, iv):
    """Aggregate columns shared by the recruiter / source reports."""
    return [
        func.count().label("candidates"),
        func.count().filter(reached >= 1).label("shortlisted"),
        func.count().filter(iv.c.n > 0).label("interviewed"),
        func.count().filter(reached >= 5).label("offered"),
        func.count().filter(Candidate.status == "Joined").label("joined"),
        func.count().filter(Candidate.status == "Rejected").label("rejected"),
    ]


async def hiring_funnel(db: AsyncSession, f: PipelineFilters) -> HiringFunnel:
    stmt, _, _ = _pipeline_stmt(f, lambda r, iv: [r.label("reached"), Candidate.status])
    rows = (await db.execute(stmt)).all()
    ranks = [r for r, _ in rows]
    stages: list[FunnelStage] = []
    base = prev = None
    for key, label, rank in FUNNEL_STAGES:
        n = sum(1 for r in ranks if r >= rank)
        if base is None:
            base = n
        stages.append(
            FunnelStage(
                phase=key, label=label, reached=n,
                conversion_from_previous=_rate(n, prev) if prev is not None else None,
                conversion_from_applied=_rate(n, base) if rank else None,
            )
        )
        prev = n
    return HiringFunnel(
        total=len(rows), rejected=sum(1 for _, st in rows if st == "Rejected"), stages=stages
    )


def _summary(rows) -> RecruiterPerformanceSummary:
    tot = [sum(getattr(r, k) for r in rows) for k in
           ("candidates", "shortlisted", "interviewed", "offered", "joined", "rejected")]
    return RecruiterPerformanceSummary(
        candidates=tot[0], shortlisted=tot[1], interviewed=tot[2], offered=tot[3], joined=tot[4],
        rejected=tot[5], join_rate=_rate(tot[4], tot[0]),
    )


async def recruiter_performance(
    db: AsyncSession, f: PipelineFilters, params: ListParams
) -> RecruiterPerformance:
    stmt, _, _ = _pipeline_stmt(
        f, lambda r, iv: [Candidate.recruiter_id, Employee.first_name, Employee.last_name, *_counters(r, iv)]
    )
    stmt = stmt.join(Employee, Employee.id == Candidate.recruiter_id)
    if params.search and params.search.strip():
        term = f"%{params.search.strip()}%"
        stmt = stmt.where(or_(Employee.first_name.ilike(term), Employee.last_name.ilike(term)))
    stmt = stmt.group_by(Candidate.recruiter_id, Employee.first_name, Employee.last_name)
    all_rows = (await db.execute(stmt)).all()

    data = [
        RecruiterPerformanceRow(
            recruiter=Ref(id=r.recruiter_id, name=f"{r.first_name} {r.last_name}".strip()),
            candidates=r.candidates, shortlisted=r.shortlisted, interviewed=r.interviewed,
            offered=r.offered, joined=r.joined, rejected=r.rejected,
            interview_rate=_rate(r.interviewed, r.candidates), offer_rate=_rate(r.offered, r.candidates),
            join_rate=_rate(r.joined, r.candidates),
        )
        for r in all_rows
    ]
    summary = _summary(data)
    sort_keys = {
        "recruiterName": lambda d: d.recruiter.name.lower(), "candidates": lambda d: d.candidates,
        "shortlisted": lambda d: d.shortlisted, "interviewed": lambda d: d.interviewed,
        "offered": lambda d: d.offered, "joined": lambda d: d.joined, "rejected": lambda d: d.rejected,
        "interviewRate": lambda d: d.interview_rate or 0, "offerRate": lambda d: d.offer_rate or 0,
        "joinRate": lambda d: d.join_rate or 0,
    }
    spec = [k.strip() for k in params.sort.split(",") if k.strip()]
    spec = [k for k in spec if k.lstrip("-+") in sort_keys] or ["-candidates", "recruiterName"]
    for key in reversed(spec):  # stable multi-key sort
        data.sort(key=sort_keys[key.lstrip("-+")], reverse=key.startswith("-"))
    start = (params.page - 1) * params.page_size
    return RecruiterPerformance(
        data=data[start : start + params.page_size],
        meta=PageMeta(page=params.page, page_size=params.page_size, total=len(data)),
        summary=summary,
    )


async def source_effectiveness(db: AsyncSession, f: PipelineFilters) -> SourceEffectiveness:
    src = func.coalesce(func.nullif(func.trim(Candidate.source), ""), "Unknown")
    stmt, _, _ = _pipeline_stmt(f, lambda r, iv: [src.label("source"), *_counters(r, iv)])
    stmt = stmt.group_by(src)
    rows = (await db.execute(stmt)).all()
    data = [
        SourceEffectivenessRow(
            source=r.source, candidates=r.candidates, shortlisted=r.shortlisted,
            interviewed=r.interviewed, offered=r.offered, joined=r.joined, rejected=r.rejected,
            shortlist_rate=_rate(r.shortlisted, r.candidates), offer_rate=_rate(r.offered, r.candidates),
            join_rate=_rate(r.joined, r.candidates),
        )
        for r in rows
    ]
    data.sort(key=lambda d: (-d.candidates, d.source.lower()))
    return SourceEffectiveness(data=data, summary=_summary(data))


# ======================================================================================
# Time to fill
# ======================================================================================
def _stats(values: list[int]) -> TimeToFillStats:
    if not values:
        return TimeToFillStats(count=0, average=None, median=None, min=None, max=None)
    return TimeToFillStats(
        count=len(values), average=round(statistics.mean(values), 1),
        median=float(statistics.median(values)), min=min(values), max=max(values),
    )


async def time_to_fill(
    db: AsyncSession, client_id: str | None, date_from: date | None, date_to: date | None,
    params: ListParams,
) -> TimeToFill:
    """Per requirement: days from posted date to first join, and to full fill.

    A candidate's join date is the joining date of their Accepted offer, else the date their record
    was last updated (when they were moved to Joined). Windows filter on the requirement's posted date.
    """
    accepted = (
        select(Offer.candidate_id.label("cid"), func.max(Offer.joining_date).label("jd"))
        .where(Offer.status == "Accepted")
        .group_by(Offer.candidate_id)
        .subquery()
    )
    joined_on = func.coalesce(accepted.c.jd, cast(Candidate.updated_at, Date))
    stmt = (
        select(Client.id, Client.name, Job.id, Job.title, Job.posted_date, Job.vacancies, joined_on)
        .select_from(Candidate)
        .join(Job, Candidate.job_id == Job.id)
        .join(Client, Job.client_id == Client.id)
        .outerjoin(accepted, accepted.c.cid == Candidate.id)
        .where(Candidate.status == "Joined")
    )
    if client_id:
        stmt = stmt.where(Job.client_id == client_id)
    if date_from:
        stmt = stmt.where(Job.posted_date >= date_from)
    if date_to:
        stmt = stmt.where(Job.posted_date <= date_to)
    if params.search and params.search.strip():
        term = f"%{params.search.strip()}%"
        stmt = stmt.where(or_(Client.name.ilike(term), Job.title.ilike(term)))

    per_job: dict[str, dict] = {}
    for cid, cname, jid, title, posted, vac, jd in (await db.execute(stmt)).all():
        j = per_job.setdefault(
            jid, {"cid": cid, "cname": cname, "title": title, "posted": posted, "vac": vac, "dates": []}
        )
        j["dates"].append(jd)

    data: list[TimeToFillRow] = []
    for jid, j in per_job.items():
        dates = sorted(j["dates"])
        first = dates[0]
        filled = dates[j["vac"] - 1] if len(dates) >= j["vac"] >= 1 else None  # date the last seat was taken
        data.append(
            TimeToFillRow(
                client_id=j["cid"], client_name=j["cname"], job_id=jid, requirement_name=j["title"],
                posted_date=j["posted"], vacancies=j["vac"], joined=len(dates), first_joined_on=first,
                time_to_first_join_days=max((first - j["posted"]).days, 0),
                filled_on=filled,
                time_to_fill_days=max((filled - j["posted"]).days, 0) if filled else None,
            )
        )

    summary = TimeToFillSummary(
        requirements_with_joins=len(data),
        requirements_filled=sum(1 for d in data if d.filled_on),
        time_to_first_join=_stats([d.time_to_first_join_days for d in data]),
        time_to_fill=_stats([d.time_to_fill_days for d in data if d.time_to_fill_days is not None]),
    )
    sort_keys = {
        "clientName": lambda d: d.client_name.lower(), "requirementName": lambda d: d.requirement_name.lower(),
        "postedDate": lambda d: d.posted_date, "joined": lambda d: d.joined,
        "timeToFirstJoinDays": lambda d: d.time_to_first_join_days,
        "timeToFillDays": lambda d: d.time_to_fill_days,
    }
    spec = [k.strip() for k in params.sort.split(",") if k.strip()]
    spec = [k for k in spec if k.lstrip("-+") in sort_keys] or ["-timeToFirstJoinDays"]
    data.sort(key=lambda d: d.requirement_name.lower())
    for key in reversed(spec):
        name = key.lstrip("-+")
        if name == "timeToFillDays":  # unfilled requirements (null) always sort last
            filled = [d for d in data if d.time_to_fill_days is not None]
            unfilled = [d for d in data if d.time_to_fill_days is None]
            filled.sort(key=sort_keys[name], reverse=key.startswith("-"))
            data = filled + unfilled
        else:
            data.sort(key=sort_keys[name], reverse=key.startswith("-"))
    start = (params.page - 1) * params.page_size
    return TimeToFill(
        data=data[start : start + params.page_size],
        meta=PageMeta(page=params.page, page_size=params.page_size, total=len(data)),
        summary=summary,
    )


# ======================================================================================
# Offer analytics
# ======================================================================================
async def offer_analytics(
    db: AsyncSession, client_id: str | None, job_id: str | None,
    date_from: date | None, date_to: date | None,
) -> OfferAnalytics:
    stmt = (
        select(
            Offer.status, Offer.currency, Offer.offered_ctc, Offer.joining_date,
            Candidate.status, Candidate.current_ctc, Candidate.expected_ctc, Client.id, Client.name,
        )
        .select_from(Offer)
        .join(Candidate, Offer.candidate_id == Candidate.id)
        .join(Job, Offer.job_id == Job.id)
        .join(Client, Job.client_id == Client.id)
    )
    if client_id:
        stmt = stmt.where(Job.client_id == client_id)
    if job_id:
        stmt = stmt.where(Offer.job_id == job_id)
    if date_from:
        stmt = stmt.where(Offer.offer_date >= date_from)
    if date_to:
        stmt = stmt.where(Offer.offer_date <= date_to)
    rows = (await db.execute(stmt)).all()

    today = datetime.now(UTC).date()
    by_status: dict[str, int] = {s: 0 for s in ("Draft", "Released", "Accepted", "Rejected", "Expired")}
    clients: dict[str, dict] = {}
    currencies: set[str] = set()
    ctcs, hikes, gaps = [], [], []
    joined = not_joined = 0
    for o_status, cur, ctc, joining, c_status, cur_ctc, exp_ctc, cid, cname in rows:
        by_status[o_status] = by_status.get(o_status, 0) + 1
        if o_status == "Draft":
            continue
        cl = clients.setdefault(cid, {"name": cname, "issued": 0, "Accepted": 0, "Rejected": 0, "Expired": 0})
        cl["issued"] += 1
        if o_status in ("Accepted", "Rejected", "Expired"):
            cl[o_status] += 1
        currencies.add(cur)
        ctcs.append(ctc)
        if cur_ctc and cur_ctc > 0:
            hikes.append((ctc - cur_ctc) / cur_ctc * 100)
        if exp_ctc and exp_ctc > 0:
            gaps.append((ctc - exp_ctc) / exp_ctc * 100)
        if o_status == "Accepted":
            if c_status == "Joined":
                joined += 1
            elif joining <= today:
                not_joined += 1

    accepted, rejected, expired = by_status["Accepted"], by_status["Rejected"], by_status["Expired"]
    issued = len(ctcs)
    single = len(currencies) == 1
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None  # noqa: E731
    summary = OfferSummary(
        total=len(rows), issued=issued, accepted=accepted, rejected=rejected, expired=expired,
        pending=by_status["Released"], acceptance_rate=_rate(accepted, issued),
        decided_acceptance_rate=_rate(accepted, accepted + rejected + expired),
        joined=joined, accepted_not_joined=not_joined, join_rate=_rate(joined, accepted),
        currency=next(iter(currencies)) if single else None,
        avg_offered_ctc=avg(ctcs) if single else None,
        avg_hike_percent=avg(hikes), avg_negotiation_gap_percent=avg(gaps),
    )
    by_client = [
        OfferClientRow(
            client_id=cid, client_name=c["name"], issued=c["issued"], accepted=c["Accepted"],
            rejected=c["Rejected"], expired=c["Expired"], acceptance_rate=_rate(c["Accepted"], c["issued"]),
        )
        for cid, c in sorted(clients.items(), key=lambda kv: (-kv[1]["issued"], kv[1]["name"].lower()))
    ]
    return OfferAnalytics(
        summary=summary, by_client=by_client,
        by_status=[OfferStatusCount(status=s, count=n) for s, n in by_status.items()],
    )
