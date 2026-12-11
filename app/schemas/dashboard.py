from app.schemas.common import CamelModel
from app.schemas.recruitment import StatusCount


class DashboardSummary(CamelModel):
    employees: int  # excludes inactive
    onboarding_employees: int
    offboarding_employees: int
    assets: int  # all assets
    assigned_assets: int
    available_assets: int
    open_tickets: int  # not Resolved/Closed
    breached_tickets: int
    open_jobs: int
    candidates: int


class DepartmentCount(CamelModel):
    department_id: str
    name: str
    count: int


class SourceCount(CamelModel):
    source: str
    count: int


class RecruitmentStats(CamelModel):
    open_jobs: int
    total_candidates: int
    interviews_scheduled: int  # status Scheduled or Rescheduled
    offers_released: int  # offers currently Released (awaiting a decision)
    joined: int


class RecruitmentDashboard(CamelModel):
    stats: RecruitmentStats
    pipeline: list[StatusCount]
    sources: list[SourceCount]
