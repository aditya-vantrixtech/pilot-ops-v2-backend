from datetime import date, datetime

from app.schemas.common import CamelModel, PageMeta, Ref


class PhaseCount(CamelModel):
    phase: str
    label: str
    count: int


class InterviewScheduled(CamelModel):
    round: str  # Screening | Technical Round | Manager Round | HR Round
    scheduled_at: datetime
    mode: str


class ClientReportSummary(CamelModel):
    total: int
    by_phase: list[PhaseCount]


class ClientReportRow(CamelModel):
    candidate_id: str
    candidate_name: str
    job_id: str
    position: str  # job title
    phase: str
    phase_label: str
    status: str  # raw candidate status
    interview_scheduled: InterviewScheduled | None
    recruiter: Ref
    source: str
    applied_at: datetime


class ClientReport(CamelModel):
    client: Ref
    job: Ref | None  # null = all requirements
    summary: ClientReportSummary
    data: list[ClientReportRow]
    meta: PageMeta


class SupplyDemandRow(CamelModel):
    client_id: str
    client_name: str
    job_id: str
    requirement_name: str
    job_status: str
    positions_opened: int
    candidates_submitted: int
    selected: int  # candidates currently at Offer Released
    joined: int
    open_gap: int  # max(positionsOpened - joined, 0)
    coverage: float | None  # candidatesSubmitted / positionsOpened (null when 0 positions)


class SupplyDemandSummary(CamelModel):
    positions_opened: int
    candidates_submitted: int
    selected: int
    joined: int
    open_gap: int


class SupplyDemand(CamelModel):
    data: list[SupplyDemandRow]
    meta: PageMeta
    summary: SupplyDemandSummary


# ---- hiring funnel -------------------------------------------------------------------------
class FunnelStage(CamelModel):
    phase: str
    label: str
    reached: int  # candidates that got at least this far (cumulative)
    conversion_from_previous: float | None  # reached / previous stage (null for the first stage or 0 base)
    conversion_from_applied: float | None  # reached / applied


class HiringFunnel(CamelModel):
    total: int
    rejected: int  # currently Rejected (they still count in the stages they reached)
    stages: list[FunnelStage]


# ---- recruiter performance --------------------------------------------------------------------
class RecruiterPerformanceRow(CamelModel):
    recruiter: Ref
    candidates: int
    shortlisted: int
    interviewed: int
    offered: int
    joined: int
    rejected: int
    interview_rate: float | None  # interviewed / candidates
    offer_rate: float | None  # offered / candidates
    join_rate: float | None  # joined / candidates


class RecruiterPerformanceSummary(CamelModel):
    candidates: int
    shortlisted: int
    interviewed: int
    offered: int
    joined: int
    rejected: int
    join_rate: float | None


class RecruiterPerformance(CamelModel):
    data: list[RecruiterPerformanceRow]
    meta: PageMeta
    summary: RecruiterPerformanceSummary


# ---- source effectiveness ---------------------------------------------------------------------
class SourceEffectivenessRow(CamelModel):
    source: str  # "Unknown" when blank
    candidates: int
    shortlisted: int
    interviewed: int
    offered: int
    joined: int
    rejected: int
    shortlist_rate: float | None
    offer_rate: float | None
    join_rate: float | None


class SourceEffectiveness(CamelModel):
    data: list[SourceEffectivenessRow]
    summary: RecruiterPerformanceSummary


# ---- time to fill -----------------------------------------------------------------------------
class TimeToFillRow(CamelModel):
    client_id: str
    client_name: str
    job_id: str
    requirement_name: str
    posted_date: date
    vacancies: int
    joined: int
    first_joined_on: date
    time_to_first_join_days: int
    filled_on: date | None  # set once joined >= vacancies
    time_to_fill_days: int | None


class TimeToFillStats(CamelModel):
    count: int
    average: float | None
    median: float | None
    min: int | None
    max: int | None


class TimeToFillSummary(CamelModel):
    requirements_with_joins: int
    requirements_filled: int
    time_to_first_join: TimeToFillStats
    time_to_fill: TimeToFillStats


class TimeToFill(CamelModel):
    data: list[TimeToFillRow]
    meta: PageMeta
    summary: TimeToFillSummary


# ---- offer analytics --------------------------------------------------------------------------
class OfferStatusCount(CamelModel):
    status: str
    count: int


class OfferClientRow(CamelModel):
    client_id: str
    client_name: str
    issued: int
    accepted: int
    rejected: int
    expired: int
    acceptance_rate: float | None


class OfferSummary(CamelModel):
    total: int
    issued: int  # everything except Draft
    accepted: int
    rejected: int
    expired: int
    pending: int  # Released, awaiting decision
    acceptance_rate: float | None  # accepted / issued
    decided_acceptance_rate: float | None  # accepted / (accepted + rejected + expired)
    joined: int  # accepted offers whose candidate has Joined
    accepted_not_joined: int  # accepted, joining date passed, candidate not Joined
    join_rate: float | None  # joined / accepted
    currency: str | None  # null when offers span several currencies
    avg_offered_ctc: float | None  # only when a single currency
    avg_hike_percent: float | None  # offered vs candidate's current CTC
    avg_negotiation_gap_percent: float | None  # (offered - expected) / expected; negative = under expectation


class OfferAnalytics(CamelModel):
    summary: OfferSummary
    by_status: list[OfferStatusCount]
    by_client: list[OfferClientRow]


# ======================================================================================
# HR reports
# ======================================================================================
class HeadcountMonth(CamelModel):
    month: str  # YYYY-MM
    opening: int
    joiners: int
    leavers: int
    closing: int


class HeadcountSummary(CamelModel):
    opening: int
    joiners: int
    leavers: int
    closing: int
    net_change: int


class HeadcountTrend(CamelModel):
    date_from: date
    date_to: date
    months: list[HeadcountMonth]
    summary: HeadcountSummary


class AttrDepartmentRow(CamelModel):
    department: Ref
    leavers: int
    average_headcount: float
    attrition_rate: float | None


class AttrTenureBand(CamelModel):
    band: str  # "<1y" | "1-2y" | "2-5y" | "5y+"
    leavers: int
    share: float | None  # of all leavers


class Attrition(CamelModel):
    date_from: date
    date_to: date
    opening_headcount: int
    closing_headcount: int
    average_headcount: float
    leavers: int
    attrition_rate: float | None  # leavers / average headcount for the period
    annualized_rate: float | None  # scaled to 365 days
    avg_tenure_at_exit_years: float | None
    by_department: list[AttrDepartmentRow]
    by_tenure: list[AttrTenureBand]


class MixItem(CamelModel):
    id: str | None = None  # set for departments
    label: str
    count: int
    share: float | None


class WorkforceMix(CamelModel):
    total: int  # active headcount (everyone not inactive)
    by_department: list[MixItem]
    by_location: list[MixItem]
    by_employment_type: list[MixItem]
    by_work_mode: list[MixItem]
    by_gender: list[MixItem]
    by_experience: list[MixItem]


class OnboardingRow(CamelModel):
    employee: Ref
    department: Ref
    status: str  # onboarding | offboarding
    join_date: date
    exit_date: date | None
    tasks_total: int
    tasks_completed: int
    tasks_overdue: int
    progress: float | None  # completed tasks / total tasks
    steps_total: int
    steps_completed: int
    steps_in_progress: int
    steps_pending: int


class OnboardingSummary(CamelModel):
    onboarding_employees: int
    offboarding_employees: int
    tasks_total: int
    tasks_completed: int
    tasks_overdue: int
    steps_total: int
    steps_completed: int


class OnboardingProgress(CamelModel):
    data: list[OnboardingRow]
    meta: PageMeta
    summary: OnboardingSummary


class ProbationRow(CamelModel):
    employee: Ref
    department: Ref
    status: str | None  # ongoing | confirmed | extended
    start_date: date | None
    end_date: date | None
    review_date: date | None
    days_to_end: int | None  # negative = past the end date
    ending_soon: bool
    review_overdue: bool
    end_overdue: bool


class ProbationSummary(CamelModel):
    total: int
    ongoing: int
    confirmed: int
    extended: int
    ending_soon: int  # end date within `windowDays`, not yet confirmed
    review_overdue: int  # review date passed, not yet confirmed
    end_overdue: int  # end date passed, not yet confirmed
    window_days: int


class ProbationTracker(CamelModel):
    data: list[ProbationRow]
    meta: PageMeta
    summary: ProbationSummary
