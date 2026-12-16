from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Table,
    Text,
)
from sqlalchemy.orm import Mapped, joinedload, mapped_column, relationship, selectinload

from app.core.config import get_settings
from app.models.base import Base, TimestampMixin, pk
from app.models.employee import Employee
from app.models.org import Department
from app.models.skill import Skill

job_skills = Table(
    "job_skills",
    Base.metadata,
    Column("job_id", ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True),
    Column("skill_id", ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True, index=True),
)

candidate_skills = Table(
    "candidate_skills",
    Base.metadata,
    Column("candidate_id", ForeignKey("candidates.id", ondelete="CASCADE"), primary_key=True),
    Column("skill_id", ForeignKey("skills.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Client(TimestampMixin, Base):
    __tablename__ = "clients"

    id: Mapped[str] = pk("cli")
    name: Mapped[str] = mapped_column(String(200), unique=True)
    logo_url: Mapped[str | None] = mapped_column(String(500))
    industry: Mapped[str] = mapped_column(String(120), default="")
    website: Mapped[str] = mapped_column(String(300), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    locations: Mapped[list[str]] = mapped_column(JSON, default=list)
    emails: Mapped[list[str]] = mapped_column(JSON, default=list)
    phone_numbers: Mapped[list[str]] = mapped_column(JSON, default=list)
    contact_person: Mapped[str] = mapped_column(String(150), default="")
    status: Mapped[str] = mapped_column(String(20), default="Active", index=True)


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"

    id: Mapped[str] = pk("job")
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    client_id: Mapped[str] = mapped_column(ForeignKey("clients.id"), index=True)
    department_id: Mapped[str] = mapped_column(ForeignKey("departments.id"), index=True)
    employment_type: Mapped[str] = mapped_column(String(40), default="")
    experience: Mapped[str] = mapped_column(String(60), default="")
    location: Mapped[str] = mapped_column(String(150), default="")
    work_mode: Mapped[str] = mapped_column(String(40), default="")
    budget_max: Mapped[float | None] = mapped_column(Numeric(14, 2, asdecimal=False))  # max annual salary
    max_notice_days: Mapped[int | None] = mapped_column(Integer)
    vacancies: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(20), default="Open", index=True)
    responsibilities: Mapped[list[str]] = mapped_column(JSON, default=list)
    requirements: Mapped[list[str]] = mapped_column(JSON, default=list)
    benefits: Mapped[list[str]] = mapped_column(JSON, default=list)
    posted_date: Mapped[date] = mapped_column(Date)
    closing_date: Mapped[date | None] = mapped_column(Date)

    client: Mapped[Client] = relationship(lazy="raise_on_sql")
    department: Mapped[Department] = relationship(lazy="raise_on_sql")
    skills: Mapped[list[Skill]] = relationship(secondary=job_skills, lazy="raise_on_sql")

    @property
    def name(self) -> str:  # used when a Job is rendered as a Ref
        return self.title

    @property
    def skill_ids(self) -> list[str]:
        return [s.id for s in self.skills]


class Candidate(TimestampMixin, Base):
    __tablename__ = "candidates"

    id: Mapped[str] = pk("cnd")
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), index=True)
    phone: Mapped[str] = mapped_column(String(40), default="")
    current_company: Mapped[str] = mapped_column(String(200), default="")
    designation: Mapped[str] = mapped_column(String(150), default="")
    experience: Mapped[float] = mapped_column(Numeric(4, 1, asdecimal=False), default=0)
    notice_period: Mapped[int] = mapped_column(Integer, default=0)  # days
    current_ctc: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    expected_ctc: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False), default=0)
    location: Mapped[str] = mapped_column(String(150), default="")
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="Applied", index=True)
    source: Mapped[str] = mapped_column(String(80), default="", index=True)
    recruiter_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), index=True)
    reference_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL")
    )

    job: Mapped[Job] = relationship(lazy="raise_on_sql")
    recruiter: Mapped[Employee] = relationship(foreign_keys=[recruiter_id], lazy="raise_on_sql")
    reference: Mapped[Employee | None] = relationship(
        foreign_keys=[reference_id], lazy="raise_on_sql"
    )
    skills: Mapped[list[Skill]] = relationship(secondary=candidate_skills, lazy="raise_on_sql")

    @property
    def name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    @property
    def skill_ids(self) -> list[str]:
        return [s.id for s in self.skills]


class CandidateDocument(TimestampMixin, Base):
    __tablename__ = "candidate_documents"

    id: Mapped[str] = pk("cdoc")
    candidate_id: Mapped[str] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    type: Mapped[str] = mapped_column(String(40), index=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    stored_name: Mapped[str] = mapped_column(String(80))
    uploaded_by_id: Mapped[str] = mapped_column(String(40))  # user id (usr_...) or employee id: no FK

    @property
    def url(self) -> str:
        base = get_settings().public_base_url.rstrip("/")
        return f"{base}/api/v1/files/{self.stored_name}"


class CandidateNote(TimestampMixin, Base):
    __tablename__ = "candidate_notes"

    id: Mapped[str] = pk("note")
    candidate_id: Mapped[str] = mapped_column(
        ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[str] = mapped_column(String(40))  # user id (usr_...) or employee id: no FK
    message: Mapped[str] = mapped_column(Text)


class Interview(TimestampMixin, Base):
    __tablename__ = "interviews"

    id: Mapped[str] = pk("int")
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id"), index=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    round: Mapped[str] = mapped_column(String(30))
    interviewer_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), index=True)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    duration: Mapped[int] = mapped_column(Integer, default=60)  # minutes
    mode: Mapped[str] = mapped_column(String(20))
    meeting_link: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="Scheduled", index=True)
    feedback: Mapped[str | None] = mapped_column(Text)
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    recommendation: Mapped[str | None] = mapped_column(String(20))

    candidate: Mapped[Candidate] = relationship(lazy="raise_on_sql")
    job: Mapped[Job] = relationship(lazy="raise_on_sql")
    interviewer: Mapped[Employee] = relationship(lazy="raise_on_sql")


class Offer(TimestampMixin, Base):
    __tablename__ = "offers"

    id: Mapped[str] = pk("off")
    candidate_id: Mapped[str] = mapped_column(ForeignKey("candidates.id"), index=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id"), index=True)
    offered_ctc: Mapped[float] = mapped_column(Numeric(14, 2, asdecimal=False))
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    joining_date: Mapped[date] = mapped_column(Date)
    offer_date: Mapped[date] = mapped_column(Date)
    expiry_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="Draft", index=True)
    approved_by_id: Mapped[str] = mapped_column(ForeignKey("employees.id"))
    remarks: Mapped[str | None] = mapped_column(Text)

    candidate: Mapped[Candidate] = relationship(lazy="raise_on_sql")
    job: Mapped[Job] = relationship(lazy="raise_on_sql")
    approved_by: Mapped[Employee] = relationship(lazy="raise_on_sql")


def job_load_options() -> list:
    return [joinedload(Job.client), joinedload(Job.department), selectinload(Job.skills)]


def candidate_load_options() -> list:
    return [
        joinedload(Candidate.job),
        joinedload(Candidate.recruiter),
        joinedload(Candidate.reference),
        selectinload(Candidate.skills),
    ]


def interview_load_options() -> list:
    return [
        joinedload(Interview.candidate),
        joinedload(Interview.job),
        joinedload(Interview.interviewer),
    ]


def offer_load_options() -> list:
    return [joinedload(Offer.candidate), joinedload(Offer.job), joinedload(Offer.approved_by)]
