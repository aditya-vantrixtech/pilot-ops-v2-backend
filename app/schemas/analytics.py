from datetime import datetime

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
