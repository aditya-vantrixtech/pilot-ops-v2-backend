from datetime import date
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.common import BaseOut, CamelModel, Ref, partial

EmployeeStatus = Literal["active", "onboarding", "offboarding", "probation", "inactive"]
EmploymentType = Literal["full-time", "part-time", "contract", "intern"]
WorkMode = Literal["office", "hybrid", "remote"]
OffboardingStatus = Literal["pending", "in-progress", "completed"]
ProbationStatus = Literal["ongoing", "confirmed", "extended"]


# ---- nested ---------------------------------------------------------------
class EmergencyContactIn(CamelModel):
    name: str
    relationship: str
    phone: str
    email: str | None = None


class EmergencyContactOut(EmergencyContactIn):
    id: str
    employee_id: str


class EmploymentHistoryIn(CamelModel):
    title: str
    department_id: str
    start_date: date
    end_date: date | None = None
    type: str


class EmploymentHistoryOut(CamelModel):
    id: str
    employee_id: str
    title: str
    department_id: str
    department: Ref
    start_date: date
    end_date: date | None
    type: str


class OnboardingTaskIn(CamelModel):
    title: str
    category: str = ""
    completed: bool = False
    due_date: date | None = None
    assignee_id: str | None = None


class OnboardingTaskOut(CamelModel):
    id: str
    employee_id: str
    title: str
    category: str
    completed: bool
    due_date: date | None
    assignee_id: str | None
    assignee: Ref | None


OnboardingTaskPatch = partial(OnboardingTaskIn, "OnboardingTaskPatch")


class OffboardingStepIn(CamelModel):
    title: str
    description: str = ""
    status: OffboardingStatus = "pending"
    owner_id: str


class OffboardingStepOut(CamelModel):
    id: str
    employee_id: str
    title: str
    description: str
    status: OffboardingStatus
    owner_id: str
    owner: Ref


OffboardingStepPatch = partial(OffboardingStepIn, "OffboardingStepPatch")


class PermissionItemIn(CamelModel):
    """PUT permissions item. Known id -> update `granted`; no/unknown id + name -> create."""

    id: str | None = None
    name: str | None = None
    granted: bool


class PermissionOut(CamelModel):
    id: str
    employee_id: str
    name: str
    granted: bool


class ProbationIn(CamelModel):
    is_on_probation: bool
    start_date: date | None = None
    end_date: date | None = None
    review_date: date | None = None
    status: ProbationStatus | None = None


class ProbationOut(ProbationIn):
    id: str
    employee_id: str


# ---- employee -------------------------------------------------------------
class EmployeeIn(CamelModel):
    employee_code: str
    first_name: str
    last_name: str
    email: str
    phone: str = ""
    birthday: date | None = None
    gender: str | None = None
    nationality: str | None = None
    marital_status: str | None = None
    blood_group: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    postal_code: str | None = None
    title: str
    role: str
    department_id: str
    team_id: str
    manager_id: str | None = None
    status: EmployeeStatus = "active"
    employment_type: EmploymentType = "full-time"
    work_mode: WorkMode | None = None
    join_date: date
    exit_date: date | None = None
    work_anniversary: date | None = None
    location: str = ""
    current_project: str | None = None
    experience: float | None = None
    current_salary: float | None = None
    currency: str | None = None
    notice_period: str | None = None
    skill_ids: list[str] = []
    expertise_tags: list[str] | None = None
    certifications: list[str] | None = None


EmployeePatch = partial(EmployeeIn, "EmployeePatch")


class EmployeeOut(BaseOut):
    employee_code: str
    first_name: str
    last_name: str
    email: str
    phone: str
    birthday: date | None
    gender: str | None
    nationality: str | None
    marital_status: str | None
    blood_group: str | None
    address: str | None
    city: str | None
    state: str | None
    country: str | None
    postal_code: str | None
    title: str
    role: str
    department_id: str
    department: Ref
    team_id: str
    team: Ref
    manager_id: str | None
    manager: Ref | None
    status: EmployeeStatus
    employment_type: EmploymentType
    work_mode: WorkMode | None
    join_date: date
    exit_date: date | None
    work_anniversary: date | None
    location: str
    current_project: str | None
    experience: float | None
    current_salary: float | None
    currency: str | None
    notice_period: str | None
    skill_ids: list[str]
    skills: list[Ref]
    expertise_tags: list[str] | None
    certifications: list[str] | None
    emergency_contacts: list[EmergencyContactOut]
    employment_history: list[EmploymentHistoryOut]
    onboarding_tasks: list[OnboardingTaskOut]
    offboarding_steps: list[OffboardingStepOut]
    permissions: list[PermissionOut]
    probation: ProbationOut | None


class BirthdayOut(CamelModel):
    id: str
    name: str
    birthday: date
    department_id: str


# ---- documents ------------------------------------------------------------
class EmployeeDocumentOut(BaseOut):
    employee_id: str
    employee: Ref
    name: str
    type: str
    size_bytes: int
    url: str
    uploaded_by_id: str
    uploaded_by: Ref
    shared_with_employee: bool


class DocumentPatch(CamelModel):
    """Only fields that are sent change; none can be null."""

    name: str | None = Field(None, min_length=1, max_length=255)
    type: str | None = Field(None, min_length=1, max_length=80)
    shared_with_employee: bool | None = None

    @field_validator("name", "type")
    @classmethod
    def _not_blank(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v


class DocEmployee(CamelModel):
    id: str
    name: str
    title: str
    department_id: str
    department: Ref


class EmployeeDocumentGroup(CamelModel):
    employee_id: str
    employee: DocEmployee
    documents: list[EmployeeDocumentOut]


class DocumentsMeta(CamelModel):
    total_documents: int
    employees: int
    with_documents: int
    without_documents: int


class DocumentsResponse(CamelModel):
    data: list[EmployeeDocumentGroup]
    meta: DocumentsMeta
