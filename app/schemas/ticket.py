from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import BaseOut, CamelModel, Ref, partial

TicketType = Literal["Hardware", "Software", "Access", "Asset"]
TicketPriority = Literal["High", "Medium", "Low"]
TicketStatus = Literal[
    "Open", "In Progress", "Pending Approval", "Escalated", "Resolved", "Closed"
]
SlaStatus = Literal["Within SLA", "Breached", "Completed"]


class TicketIn(CamelModel):
    subject: str = Field(min_length=1)
    description: str = ""
    type: TicketType
    priority: TicketPriority
    employee_id: str
    assignee_id: str | None = None
    department_id: str


class TicketPatchBase(TicketIn):
    status: TicketStatus


TicketPatch = partial(TicketPatchBase, "TicketPatch")


class CommentIn(CamelModel):
    message: str = Field(min_length=1)


class CommentOut(CamelModel):
    id: str
    ticket_id: str
    author_id: str
    author: Ref
    message: str
    created_at: datetime


class AttachmentOut(CamelModel):
    id: str
    ticket_id: str
    name: str
    url: str
    size_bytes: int
    uploaded_by_id: str


class RatingIn(CamelModel):
    satisfaction: int = Field(ge=1, le=5)


class TicketOut(BaseOut):
    subject: str
    description: str
    type: TicketType
    priority: TicketPriority
    status: TicketStatus
    employee_id: str
    requester: Ref
    assignee_id: str | None
    assignee: Ref | None
    department_id: str
    department: Ref
    due_at: datetime
    sla_status: SlaStatus
    satisfaction: int | None
    comments: list[CommentOut]
    attachments: list[AttachmentOut]


class StatusCount(CamelModel):
    status: str
    count: int


class PriorityCount(CamelModel):
    priority: str
    count: int


class SlaCount(CamelModel):
    sla_status: str
    count: int


class TicketSummary(CamelModel):
    total: int
    by_status: list[StatusCount]
    by_priority: list[PriorityCount]
    by_sla: list[SlaCount]
    average_csat: float | None
