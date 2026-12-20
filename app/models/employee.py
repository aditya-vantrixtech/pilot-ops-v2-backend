from datetime import date

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    ForeignKey,
    Numeric,
    String,
    Table,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, joinedload, mapped_column, relationship, selectinload

from app.core.config import get_settings
from app.models.base import Base, TimestampMixin, pk
from app.models.org import Department, Team
from app.models.skill import Skill

employee_skills = Table(
    "employee_skills",
    Base.metadata,
    Column("employee_id", ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True),
    Column("skill_id", ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Employee(TimestampMixin, Base):
    __tablename__ = "employees"

    id: Mapped[str] = pk("emp")
    employee_code: Mapped[str] = mapped_column(String(40), unique=True)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    phone: Mapped[str] = mapped_column(String(40), default="")
    birthday: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[str | None] = mapped_column(String(40))
    nationality: Mapped[str | None] = mapped_column(String(80))
    marital_status: Mapped[str | None] = mapped_column(String(40))
    blood_group: Mapped[str | None] = mapped_column(String(10))
    address: Mapped[str | None] = mapped_column(Text)
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    country: Mapped[str | None] = mapped_column(String(100))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(150))
    role: Mapped[str] = mapped_column(String(100))
    department_id: Mapped[str] = mapped_column(ForeignKey("departments.id"), index=True)
    team_id: Mapped[str] = mapped_column(ForeignKey("teams.id"), index=True)
    manager_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    employment_type: Mapped[str] = mapped_column(String(20), default="full-time")
    work_mode: Mapped[str | None] = mapped_column(String(20))
    join_date: Mapped[date] = mapped_column(Date)
    exit_date: Mapped[date | None] = mapped_column(Date)
    work_anniversary: Mapped[date | None] = mapped_column(Date)
    location: Mapped[str] = mapped_column(String(150), default="")
    current_project: Mapped[str | None] = mapped_column(String(200))
    experience: Mapped[float | None] = mapped_column(Numeric(5, 1, asdecimal=False))
    current_salary: Mapped[float | None] = mapped_column(Numeric(14, 2, asdecimal=False))
    currency: Mapped[str | None] = mapped_column(String(8))
    notice_period: Mapped[str | None] = mapped_column(String(40))
    expertise_tags: Mapped[list[str] | None] = mapped_column(JSON)
    certifications: Mapped[list[str] | None] = mapped_column(JSON)

    department: Mapped[Department] = relationship(foreign_keys=[department_id], lazy="raise_on_sql")
    team: Mapped[Team] = relationship(foreign_keys=[team_id], lazy="raise_on_sql")
    manager: Mapped["Employee | None"] = relationship(
        remote_side="Employee.id", foreign_keys=[manager_id], lazy="raise_on_sql"
    )
    skills: Mapped[list[Skill]] = relationship(secondary=employee_skills, lazy="raise_on_sql")

    emergency_contacts: Mapped[list["EmergencyContact"]] = relationship(
        lazy="raise_on_sql", cascade="all, delete-orphan", order_by="EmergencyContact.created_at"
    )
    employment_history: Mapped[list["EmploymentHistory"]] = relationship(
        lazy="raise_on_sql", cascade="all, delete-orphan", order_by="EmploymentHistory.start_date.desc()"
    )
    onboarding_tasks: Mapped[list["OnboardingTask"]] = relationship(
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        foreign_keys="OnboardingTask.employee_id",
        order_by="OnboardingTask.created_at",
    )
    offboarding_steps: Mapped[list["OffboardingStep"]] = relationship(
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        foreign_keys="OffboardingStep.employee_id",
        order_by="OffboardingStep.created_at",
    )
    permissions: Mapped[list["EmployeePermission"]] = relationship(
        lazy="raise_on_sql", cascade="all, delete-orphan", order_by="EmployeePermission.created_at"
    )
    probation: Mapped["Probation | None"] = relationship(
        lazy="raise_on_sql", cascade="all, delete-orphan", uselist=False
    )

    @property
    def name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def skill_ids(self) -> list[str]:
        return [s.id for s in self.skills]


class EmergencyContact(TimestampMixin, Base):
    __tablename__ = "emergency_contacts"

    id: Mapped[str] = pk("ec")
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(150))
    relationship: Mapped[str] = mapped_column(String(60))
    phone: Mapped[str] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(255))


class EmploymentHistory(TimestampMixin, Base):
    __tablename__ = "employment_history"

    id: Mapped[str] = pk("eh")
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(150))
    department_id: Mapped[str] = mapped_column(ForeignKey("departments.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    type: Mapped[str] = mapped_column(String(40))

    department: Mapped[Department] = relationship(lazy="raise_on_sql")


class OnboardingTask(TimestampMixin, Base):
    __tablename__ = "onboarding_tasks"

    id: Mapped[str] = pk("obt")
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    category: Mapped[str] = mapped_column(String(80), default="")
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    due_date: Mapped[date | None] = mapped_column(Date)
    assignee_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL")
    )

    assignee: Mapped[Employee | None] = relationship(
        foreign_keys=[assignee_id], lazy="raise_on_sql"
    )


class OffboardingStep(TimestampMixin, Base):
    __tablename__ = "offboarding_steps"

    id: Mapped[str] = pk("ofs")
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    owner_id: Mapped[str] = mapped_column(ForeignKey("employees.id"))

    owner: Mapped[Employee] = relationship(foreign_keys=[owner_id], lazy="raise_on_sql")


class EmployeePermission(TimestampMixin, Base):
    __tablename__ = "employee_permissions"

    id: Mapped[str] = pk("perm")
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(150))
    granted: Mapped[bool] = mapped_column(Boolean, default=False)


class Probation(TimestampMixin, Base):
    __tablename__ = "employee_probation"

    id: Mapped[str] = pk("prb")
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), unique=True
    )
    is_on_probation: Mapped[bool] = mapped_column(Boolean, default=False)
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    review_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str | None] = mapped_column(String(20))


class EmployeeDocument(TimestampMixin, Base):
    __tablename__ = "employee_documents"

    id: Mapped[str] = pk("doc")
    employee_id: Mapped[str] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    type: Mapped[str] = mapped_column(String(80), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    stored_name: Mapped[str] = mapped_column(String(80))
    # Uploader is the authenticated user, which may not be an employee row: no FK.
    uploaded_by_id: Mapped[str] = mapped_column(String(40))
    # HR decides what the employee may see in the portal (their own uploads are always visible).
    shared_with_employee: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )

    @property
    def url(self) -> str:
        base = get_settings().public_base_url.rstrip("/")
        return f"{base}/api/v1/employees/{self.employee_id}/documents/{self.id}"


def employee_load_options() -> list:
    """Loader options to fully hydrate an Employee response (refs + nested lists)."""
    return [
        joinedload(Employee.department),
        joinedload(Employee.team),
        joinedload(Employee.manager),
        selectinload(Employee.skills),
        selectinload(Employee.emergency_contacts),
        selectinload(Employee.employment_history).joinedload(EmploymentHistory.department),
        selectinload(Employee.onboarding_tasks).joinedload(OnboardingTask.assignee),
        selectinload(Employee.offboarding_steps).joinedload(OffboardingStep.owner),
        selectinload(Employee.permissions),
        selectinload(Employee.probation),
    ]
