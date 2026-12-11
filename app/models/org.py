from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, joinedload, mapped_column, relationship

from app.models.base import Base, TimestampMixin, pk


class Department(TimestampMixin, Base):
    __tablename__ = "departments"

    id: Mapped[str] = pk("dep")
    name: Mapped[str] = mapped_column(String(120), unique=True)
    head_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", use_alter=True, name="fk_departments_head_id", ondelete="SET NULL")
    )
    head: Mapped["Employee | None"] = relationship(  # noqa: F821
        foreign_keys=[head_id], lazy="raise_on_sql", post_update=True
    )


class Team(TimestampMixin, Base):
    __tablename__ = "teams"

    id: Mapped[str] = pk("team")
    name: Mapped[str] = mapped_column(String(120))
    department_id: Mapped[str] = mapped_column(
        ForeignKey("departments.id", ondelete="CASCADE"), index=True
    )
    lead_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", use_alter=True, name="fk_teams_lead_id", ondelete="SET NULL")
    )
    department: Mapped[Department] = relationship(foreign_keys=[department_id], lazy="raise_on_sql")
    lead: Mapped["Employee | None"] = relationship(  # noqa: F821
        foreign_keys=[lead_id], lazy="raise_on_sql", post_update=True
    )


def department_load_options() -> list:
    return [joinedload(Department.head)]


def team_load_options() -> list:
    return [joinedload(Team.department), joinedload(Team.lead)]
