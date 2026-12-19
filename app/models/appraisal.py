from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, pk
from app.models.employee import Employee
from app.models.org import Department

CYCLE_TYPES = ("quarterly", "half_yearly", "yearly")
CYCLE_STATUSES = ("draft", "open", "closed", "released")
APPRAISAL_STATUSES = ("pending_self", "self_submitted", "manager_submitted", "finalized")
GOAL_KINDS = ("kpi", "goal")
GOAL_STATUSES = ("proposed", "approved", "in_progress", "completed", "cancelled")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class AppraisalCycle(TimestampMixin, Base):
    """A review round (quarterly / half-yearly / yearly): draft -> open -> closed -> released."""

    __tablename__ = "appraisal_cycles"
    __table_args__ = (
        Index("uq_appraisal_cycles_name_lower", text("lower(name)"), unique=True),
        CheckConstraint(_in("type", CYCLE_TYPES), name="ck_appraisal_cycles_type"),
        CheckConstraint(_in("status", CYCLE_STATUSES), name="ck_appraisal_cycles_status"),
        CheckConstraint("period_end > period_start", name="ck_appraisal_cycles_period"),
    )

    id: Mapped[str] = pk("apc")
    name: Mapped[str] = mapped_column(String(150))
    type: Mapped[str] = mapped_column(String(20))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    self_due: Mapped[date] = mapped_column(Date)
    manager_due: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="draft", server_default="draft", index=True)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Appraisal(TimestampMixin, Base):
    """One employee's appraisal in one cycle. Manager and department are snapshotted at launch."""

    __tablename__ = "appraisals"
    __table_args__ = (
        UniqueConstraint("cycle_id", "employee_id", name="uq_appraisals_cycle_employee"),
        CheckConstraint(_in("status", APPRAISAL_STATUSES), name="ck_appraisals_status"),
        CheckConstraint(
            "computed_rating IS NULL OR computed_rating BETWEEN 1 AND 5", name="ck_appraisals_computed"
        ),
        CheckConstraint(
            "overall_rating IS NULL OR overall_rating BETWEEN 1 AND 5", name="ck_appraisals_overall"
        ),
        CheckConstraint(
            "override_rating IS NULL OR override_rating BETWEEN 1 AND 5", name="ck_appraisals_override"
        ),
    )

    id: Mapped[str] = pk("apr")
    cycle_id: Mapped[str] = mapped_column(
        ForeignKey("appraisal_cycles.id", ondelete="CASCADE"), index=True
    )
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    manager_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), index=True
    )
    department_id: Mapped[str | None] = mapped_column(ForeignKey("departments.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="pending_self", server_default="pending_self")
    self_summary: Mapped[str | None] = mapped_column(Text)
    manager_summary: Mapped[str | None] = mapped_column(Text)
    # computed = weighted average of the manager's scores; override = the manager's own number (needs
    # a reason); overall = what counts (override if set, else computed). Set at manager submit.
    computed_rating: Mapped[float | None] = mapped_column(Numeric(2, 1, asdecimal=False))
    override_rating: Mapped[float | None] = mapped_column(Numeric(2, 1, asdecimal=False))
    override_reason: Mapped[str | None] = mapped_column(String(1000))
    overall_rating: Mapped[float | None] = mapped_column(Numeric(2, 1, asdecimal=False))
    self_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    manager_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finalized_by: Mapped[str | None] = mapped_column(String(40))  # usr_... (no FK)

    cycle: Mapped[AppraisalCycle] = relationship(foreign_keys=[cycle_id], lazy="raise_on_sql")
    employee: Mapped[Employee] = relationship(foreign_keys=[employee_id], lazy="raise_on_sql")
    manager: Mapped[Employee | None] = relationship(foreign_keys=[manager_id], lazy="raise_on_sql")
    department: Mapped[Department | None] = relationship(
        foreign_keys=[department_id], lazy="raise_on_sql"
    )
    items: Mapped[list["AppraisalItem"]] = relationship(
        back_populates="appraisal",
        order_by="(AppraisalItem.position, AppraisalItem.id)",
        lazy="raise_on_sql",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AppraisalItem(TimestampMixin, Base):
    """One line of an appraisal: a goal/KPI (snapshot of title and weight) or the general fallback."""

    __tablename__ = "appraisal_items"
    __table_args__ = (
        UniqueConstraint("appraisal_id", "goal_id", name="uq_appraisal_items_goal"),
        # at most one general item per appraisal
        Index("uq_appraisal_items_general", "appraisal_id", unique=True, postgresql_where=text("is_general")),
        CheckConstraint("weight BETWEEN 0 AND 100", name="ck_appraisal_items_weight"),
        CheckConstraint("self_score IS NULL OR self_score BETWEEN 1 AND 5", name="ck_appraisal_items_self"),
        CheckConstraint(
            "manager_score IS NULL OR manager_score BETWEEN 1 AND 5", name="ck_appraisal_items_manager"
        ),
    )

    id: Mapped[str] = pk("api")
    appraisal_id: Mapped[str] = mapped_column(
        ForeignKey("appraisals.id", ondelete="CASCADE"), index=True
    )
    goal_id: Mapped[str | None] = mapped_column(ForeignKey("goals.id", ondelete="SET NULL"))
    is_general: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    title: Mapped[str] = mapped_column(String(200))
    weight: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    self_score: Mapped[int | None] = mapped_column(SmallInteger)
    self_comment: Mapped[str | None] = mapped_column(String(2000))
    manager_score: Mapped[int | None] = mapped_column(SmallInteger)
    manager_comment: Mapped[str | None] = mapped_column(String(2000))

    appraisal: Mapped[Appraisal] = relationship(back_populates="items", lazy="raise_on_sql")


class Goal(TimestampMixin, Base):
    """A KPI or goal for an employee, optionally attached to a cycle."""

    __tablename__ = "goals"
    __table_args__ = (
        CheckConstraint(_in("kind", GOAL_KINDS), name="ck_goals_kind"),
        CheckConstraint(_in("status", GOAL_STATUSES), name="ck_goals_status"),
        CheckConstraint("weight BETWEEN 0 AND 100", name="ck_goals_weight"),
        CheckConstraint("manual_progress BETWEEN 0 AND 100", name="ck_goals_progress"),
        CheckConstraint("target_value IS NULL OR target_value > 0", name="ck_goals_target"),
        Index("ix_goals_employee_cycle", "employee_id", "cycle_id"),
    )

    id: Mapped[str] = pk("goal")
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), index=True)
    cycle_id: Mapped[str | None] = mapped_column(
        ForeignKey("appraisal_cycles.id", ondelete="SET NULL"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(String(2000))
    target_value: Mapped[float | None] = mapped_column(Numeric(14, 2, asdecimal=False))
    current_value: Mapped[float] = mapped_column(
        Numeric(14, 2, asdecimal=False), default=0, server_default=text("0")
    )
    unit: Mapped[str | None] = mapped_column(String(40))
    weight: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="approved", index=True)
    manual_progress: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Acting user ids (`usr_...`), no FK so history survives user deletion.
    created_by: Mapped[str | None] = mapped_column(String(40))
    approved_by: Mapped[str | None] = mapped_column(String(40))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    employee: Mapped[Employee] = relationship(foreign_keys=[employee_id], lazy="raise_on_sql")
    cycle: Mapped[AppraisalCycle | None] = relationship(foreign_keys=[cycle_id], lazy="raise_on_sql")

    @property
    def progress(self) -> int:
        """0-100. Derived from current/target when a target is set, otherwise the manual value."""
        if self.target_value:
            return max(0, min(100, round((self.current_value or 0) / self.target_value * 100)))
        return self.manual_progress


class GoalUpdate(Base):
    """Append-only progress log entry."""

    __tablename__ = "goal_updates"

    id: Mapped[str] = pk("gup")
    goal_id: Mapped[str] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    value: Mapped[float | None] = mapped_column(Numeric(14, 2, asdecimal=False))
    progress: Mapped[int] = mapped_column(Integer)  # resulting 0-100 progress
    note: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
