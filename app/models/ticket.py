from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy import Sequence as SqlSequence
from sqlalchemy.orm import Mapped, joinedload, mapped_column, relationship, selectinload

from app.core.config import get_settings
from app.models.base import Base, TimestampMixin, pk
from app.models.employee import Employee
from app.models.org import Department

# Display ids: TKT-1001, TKT-1002, ... (globally unique, server generated)
ticket_number_seq = SqlSequence("ticket_number_seq", start=1001, metadata=Base.metadata)


class SlaPolicy(Base):
    """Editable SLA: hours allowed to resolve a ticket, by priority."""

    __tablename__ = "sla_policies"

    priority: Mapped[str] = mapped_column(String(10), primary_key=True)
    hours: Mapped[int] = mapped_column(Integer)


class Ticket(TimestampMixin, Base):
    __tablename__ = "tickets"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    type: Mapped[str] = mapped_column(String(20), index=True)
    priority: Mapped[str] = mapped_column(String(10), index=True)
    status: Mapped[str] = mapped_column(String(20), default="Open", index=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), index=True)
    assignee_id: Mapped[str | None] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), index=True
    )
    department_id: Mapped[str] = mapped_column(ForeignKey("departments.id"), index=True)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    satisfaction: Mapped[int | None] = mapped_column(SmallInteger)

    requester: Mapped[Employee] = relationship(foreign_keys=[employee_id], lazy="raise_on_sql")
    assignee: Mapped[Employee | None] = relationship(
        foreign_keys=[assignee_id], lazy="raise_on_sql"
    )
    department: Mapped[Department] = relationship(lazy="raise_on_sql")
    comments: Mapped[list["TicketComment"]] = relationship(
        lazy="raise_on_sql", cascade="all, delete-orphan", order_by="TicketComment.created_at"
    )
    attachments: Mapped[list["TicketAttachment"]] = relationship(
        lazy="raise_on_sql", cascade="all, delete-orphan", order_by="TicketAttachment.created_at"
    )


class TicketComment(TimestampMixin, Base):
    __tablename__ = "ticket_comments"

    id: Mapped[str] = pk("tcm")
    ticket_id: Mapped[str] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    # Author is the authenticated user, which may not be an employee row: no FK.
    author_id: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)


class TicketAttachment(TimestampMixin, Base):
    __tablename__ = "ticket_attachments"

    id: Mapped[str] = pk("tat")
    ticket_id: Mapped[str] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    stored_name: Mapped[str] = mapped_column(String(80))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    uploaded_by_id: Mapped[str] = mapped_column(String(40))

    @property
    def url(self) -> str:
        base = get_settings().public_base_url.rstrip("/")
        return f"{base}/api/v1/files/{self.stored_name}"


def ticket_load_options() -> list:
    return [
        joinedload(Ticket.requester),
        joinedload(Ticket.assignee),
        joinedload(Ticket.department),
        selectinload(Ticket.comments),
        selectinload(Ticket.attachments),
    ]
