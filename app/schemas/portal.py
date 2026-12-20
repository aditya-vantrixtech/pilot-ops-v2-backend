"""Responses and bodies of the employee self-service area (`/me/...`, `/directory`, `/celebrations`).

These are deliberately separate from the HR schemas: the HR employee record carries salary,
probation, on/offboarding and permission flags that an employee must never receive.
"""

import re
from datetime import date as Date
from typing import Literal

from pydantic import ConfigDict, Field, field_validator

from app.schemas.common import BaseOut, CamelModel, Ref
from app.schemas.employee import (
    EmergencyContactOut,
    EmploymentHistoryOut,
    WorkMode,
)
from app.schemas.holiday import HolidayType
from app.schemas.ticket import TicketPriority, TicketType

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _trim(v: str | None) -> str | None:
    """Trim; blank means "not set"."""
    if v is None:
        return None
    v = v.strip()
    return v or None


def _required(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("must not be blank")
    return v


def _valid_email(v: str | None) -> str | None:
    v = _trim(v)
    if v is not None and not _EMAIL_RE.match(v):
        raise ValueError("must be a valid email address")
    return v


# ---- profile ----------------------------------------------------------------------
class MyProfileOut(BaseOut):
    """The employee's own record. No salary, notice period, exit date, probation, onboarding /
    offboarding steps or permission flags."""

    employee_code: str
    name: str
    first_name: str
    last_name: str
    email: str
    phone: str
    birthday: Date | None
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
    department: Ref
    team: Ref
    manager: Ref | None
    status: str
    employment_type: str
    work_mode: WorkMode | None
    join_date: Date
    work_anniversary: Date | None
    location: str
    current_project: str | None
    experience: float | None
    skills: list[Ref]
    expertise_tags: list[str] | None
    certifications: list[str] | None
    emergency_contacts: list[EmergencyContactOut]
    employment_history: list[EmploymentHistoryOut]


class MyProfilePatch(CamelModel):
    """Contact details only. Anything else (name, email, job, salary...) is rejected with 422."""

    model_config = ConfigDict(extra="forbid")

    phone: str | None = Field(None, max_length=40)
    address: str | None = Field(None, max_length=500)
    city: str | None = Field(None, max_length=100)
    state: str | None = Field(None, max_length=100)
    country: str | None = Field(None, max_length=100)
    postal_code: str | None = Field(None, max_length=20)
    marital_status: str | None = Field(None, max_length=40)
    blood_group: str | None = Field(None, max_length=10)

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None

    @field_validator(
        "address", "city", "state", "country", "postal_code", "marital_status", "blood_group"
    )
    @classmethod
    def _optional_text(cls, v: str | None) -> str | None:
        return _trim(v)


class MyContactIn(CamelModel):
    name: str = Field(max_length=150)
    relationship: str = Field(max_length=60)
    phone: str = Field(max_length=40)
    email: str | None = Field(None, max_length=255)

    _check_required = field_validator("name", "relationship", "phone")(_required)
    _check_email = field_validator("email")(_valid_email)


class MyContactPatch(CamelModel):
    """Only fields that are sent change; `email: null` clears it, the rest cannot be null."""

    name: str | None = Field(None, max_length=150)
    relationship: str | None = Field(None, max_length=60)
    phone: str | None = Field(None, max_length=40)
    email: str | None = Field(None, max_length=255)

    @field_validator("name", "relationship", "phone")
    @classmethod
    def _not_blank(cls, v: str | None) -> str | None:
        return None if v is None else _required(v)

    _check_email = field_validator("email")(_valid_email)


# ---- documents --------------------------------------------------------------------
class MyDocumentOut(BaseOut):
    name: str
    type: str
    size_bytes: int
    url: str
    uploaded_by_me: bool


# ---- tickets ----------------------------------------------------------------------
class MyTicketIn(CamelModel):
    """The requester, department and status are set by the server."""

    subject: str = Field(max_length=255)
    description: str = Field("", max_length=5000)
    type: TicketType
    priority: TicketPriority

    _check_subject = field_validator("subject")(_required)


class MyCommentIn(CamelModel):
    message: str = Field(max_length=5000)

    _check_message = field_validator("message")(_required)


# ---- home summary -----------------------------------------------------------------
class SummaryGoals(CamelModel):
    active: int
    proposed: int  # mine, waiting for approval
    awaiting_my_approval: int  # my direct reports' proposals


class SummaryCycle(CamelModel):
    id: str
    name: str


class SummaryAppraisal(CamelModel):
    id: str
    cycle: SummaryCycle
    status: str
    self_due: Date
    manager_due: Date


class SummaryHoliday(CamelModel):
    id: str
    name: str
    date: Date
    type: HolidayType


class MeSummaryOut(CamelModel):
    employee_id: str
    open_tickets: int
    goals: SummaryGoals
    # Newest appraisal of mine in a cycle that is currently open, else null.
    current_appraisal: SummaryAppraisal | None
    appraisals_awaiting_my_review: int
    upcoming_holidays: list[SummaryHoliday]


# ---- directory / celebrations -----------------------------------------------------
class DirectoryOut(CamelModel):
    id: str
    name: str
    first_name: str
    last_name: str
    title: str
    department: Ref
    team: Ref
    manager: Ref | None
    email: str
    phone: str
    location: str
    work_mode: WorkMode | None


class CelebrationOut(CamelModel):
    employee_id: str
    name: str
    department: Ref
    kind: Literal["birthday", "anniversary"]
    date: Date  # the upcoming occurrence; a birthday never carries a year of birth
    years: int | None  # years of service for an anniversary


# ---- account provisioning ---------------------------------------------------------
class ProvisionIn(CamelModel):
    """Create accounts for employees that have none. `employeeIds` limits it to those employees."""

    dry_run: bool = False
    employee_ids: list[str] | None = Field(None, max_length=200)
    role_id: str | None = None


class ProvisionedUser(CamelModel):
    employee_id: str
    employee_name: str
    user_id: str | None  # null on a dry run
    username: str
    email: str
    # Shown once, never stored in clear and never logged. Null on a dry run.
    temporary_password: str | None


class ProvisionSkipped(CamelModel):
    employee_id: str
    employee_name: str | None
    reason: str


class ProvisionOut(CamelModel):
    dry_run: bool
    created: list[ProvisionedUser]
    skipped: list[ProvisionSkipped]
    # Eligible employees left for another call (a call handles at most 200).
    remaining: int

