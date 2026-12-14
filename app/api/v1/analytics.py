from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import DB, ListQuery
from app.api.helpers import get_or_404
from app.core.errors import AppError
from app.models.employee import Employee
from app.models.org import Department, Team
from app.models.recruitment import Client, Job
from app.schemas.analytics import (
    Attrition,
    ClientReport,
    HeadcountTrend,
    HiringFunnel,
    OfferAnalytics,
    OnboardingProgress,
    ProbationTracker,
    RecruiterPerformance,
    SourceEffectiveness,
    SupplyDemand,
    TimeToFill,
    WorkforceMix,
)
from app.schemas.employee import EmploymentType
from app.services import analytics as svc
from app.services import hr_analytics as hr
from app.services.analytics import PipelineFilters
from app.services.hr_analytics import HrFilters

router = APIRouter(tags=["analytics"])

Phase = Literal["applied", "shortlisted", "l1", "l2", "l3", "selected", "joined", "rejected"]


@router.get("/analytics/client-report", response_model=ClientReport)
async def client_report(
    db: DB,
    params: ListQuery,
    client_id: str = Query(..., alias="clientId"),
    job_id: str | None = Query(None, alias="jobId", description="Omit for all requirements"),
    phase: Phase | None = Query(None),
):
    """Candidates of a client with their progress phase.

    Without `jobId` the report spans every requirement (job) of the client; with it, one requirement.
    `summary.byPhase` always counts every phase (ignores `phase`) so the UI can render filter chips.
    """
    client = await get_or_404(db, Client, client_id, label="Client")
    job = None
    if job_id:
        job = await get_or_404(db, Job, job_id, label="Requirement")
        if job.client_id != client.id:
            raise AppError(
                422, "Validation failed", code="validation_error",
                fields={"jobId": "This requirement does not belong to the selected client"},
            )
    return await svc.client_report(db, client, job, phase, params)


@router.get("/analytics/supply-demand", response_model=SupplyDemand)
async def supply_demand(
    db: DB,
    params: ListQuery,
    client_id: str | None = Query(None, alias="clientId"),
    job_status: Literal["Open", "Closed", "On Hold"] | None = Query(None, alias="jobStatus"),
):
    """Per client requirement: positions opened vs candidates we submitted, with totals in `summary`.

    Sortable: clientName, requirementName, positionsOpened, candidatesSubmitted, joined, openGap, jobStatus.
    """
    if client_id:
        await get_or_404(db, Client, client_id, label="Client")
    return await svc.supply_demand(db, client_id, job_status, params)


def _check_range(date_from: date | None, date_to: date | None) -> None:
    if date_from and date_to and date_from > date_to:
        raise AppError(
            422, "Validation failed", code="validation_error",
            fields={"dateFrom": "dateFrom must be on or before dateTo"},
        )


async def _pipeline_filters(
    db: DB,
    client_id: str | None = Query(None, alias="clientId"),
    job_id: str | None = Query(None, alias="jobId"),
    recruiter_id: str | None = Query(None, alias="recruiterId"),
    date_from: date | None = Query(None, alias="dateFrom", description="Candidate created on/after"),
    date_to: date | None = Query(None, alias="dateTo", description="Candidate created on/before"),
) -> PipelineFilters:
    _check_range(date_from, date_to)
    if client_id:
        await get_or_404(db, Client, client_id, label="Client")
    if job_id:
        job = await get_or_404(db, Job, job_id, label="Requirement")
        if client_id and job.client_id != client_id:
            raise AppError(
                422, "Validation failed", code="validation_error",
                fields={"jobId": "This requirement does not belong to the selected client"},
            )
    if recruiter_id:
        await get_or_404(db, Employee, recruiter_id, label="Recruiter")
    return PipelineFilters(client_id, job_id, recruiter_id, None, date_from, date_to)


Pipeline = Annotated[PipelineFilters, Depends(_pipeline_filters)]


@router.get("/analytics/hiring-funnel", response_model=HiringFunnel)
async def hiring_funnel(db: DB, f: Pipeline):
    """Cumulative funnel Applied -> Shortlisted -> L1 -> L2 -> L3 -> Selected -> Joined with step conversion.

    Stage reached is derived from the current status and the interviews held (no stage history is stored),
    so rejected candidates still count in the stages their interviews show they reached.
    """
    return await svc.hiring_funnel(db, f)


@router.get("/analytics/recruiter-performance", response_model=RecruiterPerformance)
async def recruiter_performance(db: DB, params: ListQuery, f: Pipeline):
    """Per recruiter: candidates sourced, shortlisted, interviewed, offered, joined, rejected and rates.

    Sortable: recruiterName, candidates, shortlisted, interviewed, offered, joined, rejected,
    interviewRate, offerRate, joinRate. Default `-candidates`. `search` matches the recruiter name.
    """
    return await svc.recruiter_performance(db, f, params)


@router.get("/analytics/source-effectiveness", response_model=SourceEffectiveness)
async def source_effectiveness(db: DB, f: Pipeline):
    """Per candidate source (blank = "Unknown"): volume and how many reach shortlist, offer and joining."""
    return await svc.source_effectiveness(db, f)


@router.get("/analytics/time-to-fill", response_model=TimeToFill)
async def time_to_fill(
    db: DB,
    params: ListQuery,
    client_id: str | None = Query(None, alias="clientId"),
    date_from: date | None = Query(None, alias="dateFrom", description="Requirement posted on/after"),
    date_to: date | None = Query(None, alias="dateTo", description="Requirement posted on/before"),
):
    """Days from a requirement's posted date to its first join and to being fully filled.

    Only requirements with at least one joined candidate appear. Join date = joining date of the
    Accepted offer, else the date the candidate was moved to Joined.
    Sortable: clientName, requirementName, postedDate, joined, timeToFirstJoinDays, timeToFillDays.
    """
    _check_range(date_from, date_to)
    if client_id:
        await get_or_404(db, Client, client_id, label="Client")
    return await svc.time_to_fill(db, client_id, date_from, date_to, params)


@router.get("/analytics/offers", response_model=OfferAnalytics)
async def offer_analytics(
    db: DB,
    client_id: str | None = Query(None, alias="clientId"),
    job_id: str | None = Query(None, alias="jobId"),
    date_from: date | None = Query(None, alias="dateFrom", description="Offer dated on/after"),
    date_to: date | None = Query(None, alias="dateTo", description="Offer dated on/before"),
):
    """Offer outcomes (accepted / rejected / expired / pending), offer-to-join rate and CTC negotiation gap."""
    _check_range(date_from, date_to)
    if client_id:
        await get_or_404(db, Client, client_id, label="Client")
    if job_id:
        await get_or_404(db, Job, job_id, label="Requirement")
    return await svc.offer_analytics(db, client_id, job_id, date_from, date_to)


# ---- HR reports -------------------------------------------------------------------------------
async def _hr_filters(
    db: DB,
    department_id: str | None = Query(None, alias="departmentId"),
    team_id: str | None = Query(None, alias="teamId"),
    location: str | None = Query(None),
    employment_type: EmploymentType | None = Query(None, alias="employmentType"),
    date_from: date | None = Query(None, alias="dateFrom"),
    date_to: date | None = Query(None, alias="dateTo"),
) -> HrFilters:
    _check_range(date_from, date_to)
    if department_id:
        await get_or_404(db, Department, department_id, label="Department")
    if team_id:
        await get_or_404(db, Team, team_id, label="Team")
    return HrFilters(department_id, team_id, location, employment_type, date_from, date_to)


HrQuery = Annotated[HrFilters, Depends(_hr_filters)]


@router.get("/analytics/hr/headcount-trend", response_model=HeadcountTrend)
async def headcount_trend(db: DB, f: HrQuery):
    """Monthly opening headcount, joiners, leavers and closing headcount (default: last 12 months).

    `dateFrom`/`dateTo` pick the months (max 60). Leavers are inactive employees, dated by `exitDate`
    (falling back to the last update for records deactivated before exit dates were stored).
    """
    start, end = hr.default_period(f.date_from, f.date_to, monthly=True)
    if (end.year - start.year) * 12 + end.month - start.month + 1 > hr.MAX_MONTHS:
        raise AppError(
            422, "Validation failed", code="validation_error",
            fields={"dateFrom": f"Range cannot exceed {hr.MAX_MONTHS} months"},
        )
    return await hr.headcount_trend(db, f)


@router.get("/analytics/hr/attrition", response_model=Attrition)
async def attrition(db: DB, f: HrQuery):
    """Attrition for the period (default: last 365 days): leavers / average headcount.

    Includes an annualized rate, a per-department breakdown and leavers by tenure band at exit.
    """
    return await hr.attrition(db, f)


@router.get("/analytics/hr/workforce-mix", response_model=WorkforceMix)
async def workforce_mix(db: DB, f: HrQuery):
    """Current headcount (everyone not inactive) by department, location, employment type, work mode,
    gender and experience band. `dateFrom`/`dateTo` are ignored."""
    return await hr.workforce_mix(db, f)


@router.get("/analytics/hr/onboarding", response_model=OnboardingProgress)
async def onboarding_progress(
    db: DB,
    params: ListQuery,
    f: HrQuery,
    status: Literal["onboarding", "offboarding"] | None = Query(None),
):
    """Employees currently onboarding/offboarding with task and step progress.

    Sortable: employeeName, joinDate, tasksOverdue, progress, status (default `-tasksOverdue`).
    `search` matches the employee name; `summary` covers every page.
    """
    return await hr.onboarding_progress(db, f, status, params)


@router.get("/analytics/hr/probation", response_model=ProbationTracker)
async def probation_tracker(
    db: DB,
    params: ListQuery,
    f: HrQuery,
    status: Literal["ongoing", "confirmed", "extended"] | None = Query(None),
    window_days: int = Query(30, ge=1, le=365, alias="windowDays", description="'Ending soon' horizon"),
):
    """Employees on probation with their dates and attention flags (ending soon, review/end overdue).

    Sortable: employeeName, startDate, endDate, reviewDate, status (default `endDate`).
    """
    return await hr.probation_tracker(db, f, status, window_days, params)
