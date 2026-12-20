from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, File, Query, Response, UploadFile
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import actor_refs, apply_patch, get_or_404, validate_refs
from app.core.errors import AppError, not_found
from app.models.employee import Employee
from app.models.org import Department
from app.models.ticket import (
    Ticket,
    TicketAttachment,
    TicketComment,
    ticket_load_options,
    ticket_number_seq,
)
from app.schemas.common import Page, Ref
from app.schemas.ticket import (
    AttachmentOut,
    CommentIn,
    CommentOut,
    PriorityCount,
    RatingIn,
    SlaCount,
    StatusCount,
    TicketIn,
    TicketOut,
    TicketPatch,
    TicketSummary,
)
from app.services.sla import SLA_STATUSES, sla_hours, sla_status, sla_status_expr
from app.storage.local import delete_file, save_upload

router = APIRouter(tags=["helpdesk"])

STATUSES = ["Open", "In Progress", "Pending Approval", "Escalated", "Resolved", "Closed"]
PRIORITIES = ["High", "Medium", "Low"]


# ---- output building --------------------------------------------------------
def _comment_out(c: TicketComment, actors: dict[str, Ref]) -> CommentOut:
    return CommentOut(
        id=c.id,
        ticket_id=c.ticket_id,
        author_id=c.author_id,
        author=actors[c.author_id],
        message=c.message,
        created_at=c.created_at,
    )


AttachmentUrl = Callable[[TicketAttachment], str]


def _attachment_out(a: TicketAttachment, url_for: AttachmentUrl | None = None) -> AttachmentOut:
    """`url_for` lets self-service responses point at their own (ownership-checked) download route."""
    return AttachmentOut(
        id=a.id,
        ticket_id=a.ticket_id,
        name=a.name,
        url=url_for(a) if url_for else a.url,
        size_bytes=a.size_bytes,
        uploaded_by_id=a.uploaded_by_id,
    )


async def _outs(
    db, tickets: list[Ticket], url_for: AttachmentUrl | None = None
) -> list[TicketOut]:
    actors = await actor_refs(db, {c.author_id for t in tickets for c in t.comments})
    now = datetime.now(UTC)
    return [
        TicketOut(
            id=t.id,
            created_at=t.created_at,
            updated_at=t.updated_at,
            subject=t.subject,
            description=t.description,
            type=t.type,
            priority=t.priority,
            status=t.status,
            employee_id=t.employee_id,
            requester=Ref(id=t.requester.id, name=t.requester.name),
            assignee_id=t.assignee_id,
            assignee=Ref(id=t.assignee.id, name=t.assignee.name) if t.assignee else None,
            department_id=t.department_id,
            department=Ref(id=t.department.id, name=t.department.name),
            due_at=t.due_at,
            sla_status=sla_status(t.status, t.due_at, now),
            satisfaction=t.satisfaction,
            comments=[_comment_out(c, actors) for c in t.comments],
            attachments=[_attachment_out(a, url_for) for a in t.attachments],
        )
        for t in tickets
    ]


async def _ticket(db, ticket_id: str, populate: bool = False) -> Ticket:
    return await get_or_404(
        db, Ticket, ticket_id, ticket_load_options(), "Ticket", populate=populate
    )


async def _ticket_out(db, ticket_id: str, url_for: AttachmentUrl | None = None) -> TicketOut:
    return (await _outs(db, [await _ticket(db, ticket_id, populate=True)], url_for))[0]


async def _touch(db, ticket_id: str) -> None:
    t = await get_or_404(db, Ticket, ticket_id, label="Ticket")
    t.updated_at = datetime.now(UTC)


# ---- collection -------------------------------------------------------------
async def list_tickets_core(
    db,
    params: ListParams,
    status: str | None = None,
    priority: str | None = None,
    type: str | None = None,
    sla: str | None = None,
    assignee_id: str | None = None,
    employee_id: str | None = None,
    url_for: AttachmentUrl | None = None,
) -> Page[TicketOut]:
    """`slaStatus` is one of "Within SLA", "Breached", "Completed". `employeeId` filters by requester."""
    stmt = select(Ticket).options(*ticket_load_options())
    if status:
        stmt = stmt.where(Ticket.status == status)
    if priority:
        stmt = stmt.where(Ticket.priority == priority)
    if type:
        stmt = stmt.where(Ticket.type == type)
    if assignee_id:
        stmt = stmt.where(Ticket.assignee_id == assignee_id)
    if employee_id:
        stmt = stmt.where(Ticket.employee_id == employee_id)
    if sla:
        if sla not in SLA_STATUSES:
            raise AppError(422, "Validation failed", fields={"slaStatus": f"must be one of {list(SLA_STATUSES)}"})
        stmt = stmt.where(sla_status_expr(datetime.now(UTC)) == sla)
    rows, meta = await paginate(
        db, stmt, Ticket, params, [Ticket.id, Ticket.subject, Ticket.description]
    )
    return Page(data=await _outs(db, rows, url_for), meta=meta)


@router.get("/tickets", response_model=Page[TicketOut])
async def list_tickets(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    status: str | None = Query(None),
    priority: str | None = Query(None),
    type: str | None = Query(None),
    sla: str | None = Query(None, alias="slaStatus"),
    assignee_id: str | None = Query(None, alias="assigneeId"),
    employee_id: str | None = Query(None, alias="employeeId"),
):
    """`slaStatus` is one of "Within SLA", "Breached", "Completed". `employeeId` filters by requester."""
    return await list_tickets_core(db, params, status=status, priority=priority, type=type, sla=sla, assignee_id=assignee_id, employee_id=employee_id)


# Declared before /tickets/{ticketId} so "summary" is not read as an id.
@router.get("/tickets/summary", response_model=TicketSummary)
async def tickets_summary(db: DB, _u: CurrentUserDep):
    by_status = dict((await db.execute(select(Ticket.status, func.count()).group_by(Ticket.status))).all())
    by_priority = dict(
        (await db.execute(select(Ticket.priority, func.count()).group_by(Ticket.priority))).all()
    )
    sla_expr = sla_status_expr(datetime.now(UTC))
    by_sla = dict((await db.execute(select(sla_expr, func.count()).group_by(sla_expr))).all())
    avg = await db.scalar(select(func.avg(Ticket.satisfaction)))
    return TicketSummary(
        total=sum(by_status.values()),
        by_status=[StatusCount(status=s, count=by_status.get(s, 0)) for s in STATUSES],
        by_priority=[PriorityCount(priority=p, count=by_priority.get(p, 0)) for p in PRIORITIES],
        by_sla=[SlaCount(sla_status=s, count=by_sla.get(s, 0)) for s in SLA_STATUSES],
        average_csat=round(float(avg), 2) if avg is not None else None,
    )


async def new_ticket(db, data: dict) -> Ticket:
    """Add an Open ticket (id TKT-####, dueAt from the SLA policy). The caller validates refs and commits."""
    number = await db.scalar(select(ticket_number_seq.next_value()))
    ticket = Ticket(
        id=f"TKT-{number}",
        **data,
        status="Open",
        due_at=datetime.now(UTC) + timedelta(hours=await sla_hours(db, data["priority"])),
    )
    db.add(ticket)
    await db.flush()
    return ticket


@router.post("/tickets", response_model=TicketOut, status_code=201)
async def create_ticket(body: TicketIn, db: DB, _u: CurrentUserDep):
    """Server sets id (TKT-####), status Open, dueAt (SLA policy by priority) and slaStatus."""
    await validate_refs(
        db,
        [
            ("employeeId", Employee, body.employee_id),
            ("assigneeId", Employee, body.assignee_id),
            ("departmentId", Department, body.department_id),
        ],
    )
    ticket = await new_ticket(db, body.model_dump())
    await db.commit()
    return await _ticket_out(db, ticket.id)


@router.get("/tickets/{ticketId}", response_model=TicketOut)
async def get_ticket(ticketId: str, db: DB, _u: CurrentUserDep):
    return (await _outs(db, [await _ticket(db, ticketId)]))[0]


@router.patch("/tickets/{ticketId}", response_model=TicketOut)
async def update_ticket(ticketId: str, body: TicketPatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    """Edit, reassign and change status. A priority change recomputes dueAt from creation time."""
    ticket = await _ticket(db, ticketId)
    patch = body.model_dump(exclude_unset=True)
    if "subject" in patch and not (patch["subject"] or "").strip():
        raise AppError(422, "Validation failed", fields={"subject": "cannot be empty"})
    await validate_refs(
        db,
        [
            ("employeeId", Employee, patch.get("employee_id")),
            ("assigneeId", Employee, patch.get("assignee_id")),
            ("departmentId", Department, patch.get("department_id")),
        ],
    )
    new_priority = patch.get("priority")
    apply_patch(ticket, patch)
    if new_priority:
        ticket.due_at = ticket.created_at + timedelta(hours=await sla_hours(db, new_priority))
    await db.commit()
    return await _ticket_out(db, ticketId)


# ---- comments ---------------------------------------------------------------
@router.post("/tickets/{ticketId}/comments", response_model=CommentOut, status_code=201)
async def add_comment(ticketId: str, body: CommentIn, db: DB, user: CurrentUserDep):
    await _touch(db, ticketId)
    c = TicketComment(ticket_id=ticketId, author_id=user.id, message=body.message)
    db.add(c)
    await db.flush()
    await db.commit()
    await db.refresh(c)
    return _comment_out(c, await actor_refs(db, {c.author_id}))


# ---- attachments ------------------------------------------------------------
@router.post("/tickets/{ticketId}/attachments", response_model=AttachmentOut, status_code=201)
async def add_attachment(
    ticketId: str, db: DB, user: CurrentUserDep, file: UploadFile = File(...)
):
    await _touch(db, ticketId)  # 404 before anything is written to disk
    stored, size = await save_upload(file)
    a = TicketAttachment(
        ticket_id=ticketId,
        name=file.filename or stored,
        stored_name=stored,
        size_bytes=size,
        uploaded_by_id=user.id,
    )
    db.add(a)
    try:
        await db.flush()
        await db.commit()
    except Exception:
        delete_file(stored)
        raise
    return _attachment_out(a)


@router.delete("/tickets/{ticketId}/attachments/{attachmentId}", status_code=204)
async def delete_attachment(ticketId: str, attachmentId: str, db: DB, _u: CurrentUserDep):
    a = (
        await db.execute(
            select(TicketAttachment).where(
                TicketAttachment.id == attachmentId, TicketAttachment.ticket_id == ticketId
            )
        )
    ).scalar_one_or_none()
    if a is None:
        raise not_found("Attachment")
    stored = a.stored_name
    await db.delete(a)
    await _touch(db, ticketId)
    await db.commit()
    delete_file(stored)
    return Response(status_code=204)


# ---- rating -----------------------------------------------------------------
@router.post("/tickets/{ticketId}/rating", response_model=TicketOut)
async def rate_ticket(ticketId: str, body: RatingIn, db: DB, _u: CurrentUserDep):
    ticket = await get_or_404(db, Ticket, ticketId, label="Ticket")
    ticket.satisfaction = body.satisfaction
    await db.commit()
    return await _ticket_out(db, ticketId)
