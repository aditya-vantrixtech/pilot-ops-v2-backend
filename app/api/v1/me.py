"""Employee self-service: everything here is about the caller's own employee record.

No module permission is needed (an ordinary "Employee" role has none); instead every query is
filtered by the caller's linked employee id, which is never taken from the request. Things that
belong to somebody else are 404.
"""

from datetime import UTC, datetime

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload

from app.api.deps import DB, ListQuery, SelfDep
from app.api.helpers import actor_refs, apply_patch, field_error, get_or_404
from app.api.v1.tickets import (
    _attachment_out,
    _comment_out,
    _ticket,
    _ticket_out,
    list_tickets_core,
    new_ticket,
)
from app.core.audit import audit
from app.core.config import get_settings
from app.core.errors import AppError, not_found
from app.models.appraisal import Appraisal, AppraisalCycle, Goal
from app.models.employee import (
    EmergencyContact,
    Employee,
    EmployeeDocument,
    employee_load_options,
)
from app.models.holiday import Holiday, HolidayCalendar
from app.models.ticket import Ticket, TicketAttachment, TicketComment
from app.schemas.common import CurrentUser, Page
from app.schemas.employee import EmergencyContactOut
from app.schemas.portal import (
    MeSummaryOut,
    MyCommentIn,
    MyContactIn,
    MyContactPatch,
    MyDocumentOut,
    MyProfileOut,
    MyProfilePatch,
    MyTicketIn,
    SummaryAppraisal,
    SummaryCycle,
    SummaryGoals,
    SummaryHoliday,
)
from app.schemas.ticket import AttachmentOut, CommentOut, RatingIn, TicketOut
from app.services.portal import today
from app.storage.local import delete_file, path_for, save_upload

router = APIRouter(tags=["me"])

MAX_EMERGENCY_CONTACTS = 5
# Types an employee may file themselves. Offer letters and contracts come from HR.
EMPLOYEE_UPLOAD_TYPES = ["ID Proof", "Address Proof", "Certificate", "Other"]
_CLOSED_TICKET = ("Resolved", "Closed")


# ---- profile ----------------------------------------------------------------------------
async def _my_employee(db, user: CurrentUser, populate: bool = False) -> Employee:
    return await get_or_404(
        db, Employee, user.employee_id, employee_load_options(), "Employee", populate=populate
    )


@router.get("/me/profile", response_model=MyProfileOut)
async def my_profile(db: DB, user: SelfDep):
    """Your own record without salary, probation, on/offboarding or permission details."""
    return await _my_employee(db, user)


@router.patch("/me/profile", response_model=MyProfileOut)
async def update_my_profile(body: MyProfilePatch, db: DB, user: SelfDep):
    """Contact details only (`phone, address, city, state, country, postalCode, maritalStatus,
    bloodGroup`). Any other field is rejected with 422; ask HR to change those."""
    emp = await _my_employee(db, user)
    patch = body.model_dump(exclude_unset=True)
    apply_patch(emp, patch)  # null on `phone` is rejected
    await db.commit()
    audit("profile_updated", actor=user.id, employee=emp.id, changed=",".join(patch))
    return await _my_employee(db, user, populate=True)


# ---- emergency contacts -------------------------------------------------------------------
async def _my_contact(db, user: CurrentUser, contact_id: str) -> EmergencyContact:
    c = (
        await db.execute(
            select(EmergencyContact).where(
                EmergencyContact.id == contact_id, EmergencyContact.employee_id == user.employee_id
            )
        )
    ).scalar_one_or_none()
    if c is None:
        raise not_found("Emergency contact")
    return c


@router.get("/me/emergency-contacts", response_model=list[EmergencyContactOut])
async def my_contacts(db: DB, user: SelfDep):
    rows = await db.execute(
        select(EmergencyContact)
        .where(EmergencyContact.employee_id == user.employee_id)
        .order_by(EmergencyContact.created_at, EmergencyContact.id)
    )
    return list(rows.scalars())


@router.post("/me/emergency-contacts", response_model=EmergencyContactOut, status_code=201)
async def add_my_contact(body: MyContactIn, db: DB, user: SelfDep):
    count = await db.scalar(
        select(func.count()).select_from(EmergencyContact).where(
            EmergencyContact.employee_id == user.employee_id)
    )
    if count >= MAX_EMERGENCY_CONTACTS:
        raise field_error("_", f"You can keep at most {MAX_EMERGENCY_CONTACTS} emergency contacts")
    c = EmergencyContact(employee_id=user.employee_id, **body.model_dump())
    db.add(c)
    await db.commit()
    audit("emergency_contact_added", actor=user.id, employee=user.employee_id)
    return c


@router.patch("/me/emergency-contacts/{contactId}", response_model=EmergencyContactOut)
async def update_my_contact(contactId: str, body: MyContactPatch, db: DB, user: SelfDep):
    c = await _my_contact(db, user, contactId)
    apply_patch(c, body.model_dump(exclude_unset=True))
    await db.commit()
    audit("emergency_contact_updated", actor=user.id, employee=user.employee_id)
    return c


@router.delete("/me/emergency-contacts/{contactId}", status_code=204)
async def delete_my_contact(contactId: str, db: DB, user: SelfDep):
    await db.delete(await _my_contact(db, user, contactId))
    await db.commit()
    audit("emergency_contact_deleted", actor=user.id, employee=user.employee_id)
    return Response(status_code=204)


# ---- documents ----------------------------------------------------------------------------
def _doc_url(d: EmployeeDocument) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/api/v1/me/documents/{d.id}"


def _doc_out(d: EmployeeDocument, user: CurrentUser) -> MyDocumentOut:
    return MyDocumentOut(
        id=d.id, created_at=d.created_at, updated_at=d.updated_at, name=d.name, type=d.type,
        size_bytes=d.size_bytes, url=_doc_url(d), uploaded_by_me=d.uploaded_by_id == user.id,
    )


def _visible_docs(user: CurrentUser):
    """Mine, and either shared by HR or uploaded by me."""
    return and_(
        EmployeeDocument.employee_id == user.employee_id,
        or_(EmployeeDocument.shared_with_employee.is_(True), EmployeeDocument.uploaded_by_id == user.id),
    )


async def _my_doc(db, user: CurrentUser, doc_id: str, populate: bool = False) -> EmployeeDocument:
    stmt = select(EmployeeDocument).where(EmployeeDocument.id == doc_id, _visible_docs(user))
    if populate:
        stmt = stmt.execution_options(populate_existing=True)
    d = (await db.execute(stmt)).scalar_one_or_none()
    if d is None:
        raise not_found("Document")
    return d


@router.get("/me/documents/types", response_model=list[str])
async def my_document_types(user: SelfDep):
    """Types you may upload yourself."""
    return EMPLOYEE_UPLOAD_TYPES


@router.get("/me/documents", response_model=list[MyDocumentOut])
async def my_documents(db: DB, user: SelfDep):
    """Documents HR shared with you, plus the ones you uploaded. Newest first."""
    rows = await db.execute(
        select(EmployeeDocument).where(_visible_docs(user))
        .order_by(EmployeeDocument.created_at.desc(), EmployeeDocument.id)
    )
    return [_doc_out(d, user) for d in rows.scalars()]


@router.post("/me/documents", response_model=MyDocumentOut, status_code=201)
async def upload_my_document(
    db: DB,
    user: SelfDep,
    file: UploadFile = File(...),
    type: str = Form(...),
    name: str | None = Form(None),
):
    if type not in EMPLOYEE_UPLOAD_TYPES:
        raise field_error("type", f"Must be one of: {', '.join(EMPLOYEE_UPLOAD_TYPES)}")
    if name is not None and len(name) > 255:
        raise field_error("name", "At most 255 characters")
    stored, size = await save_upload(file)
    doc = EmployeeDocument(
        employee_id=user.employee_id, name=(name or "").strip() or file.filename or stored,
        type=type, size_bytes=size, stored_name=stored, uploaded_by_id=user.id,
    )
    db.add(doc)
    try:
        await db.commit()
    except Exception:
        delete_file(stored)
        raise
    audit("my_document_uploaded", actor=user.id, employee=user.employee_id, doc=doc.id, type=type)
    return _doc_out(await _my_doc(db, user, doc.id, populate=True), user)


@router.get("/me/documents/{docId}")
async def download_my_document(docId: str, db: DB, user: SelfDep):
    doc = await _my_doc(db, user, docId)
    p = path_for(doc.stored_name)
    if p is None:
        raise not_found("File")
    return FileResponse(p, filename=doc.name)


@router.delete("/me/documents/{docId}", status_code=204)
async def delete_my_document(docId: str, db: DB, user: SelfDep):
    """Only documents you uploaded yourself; HR's stay."""
    doc = await _my_doc(db, user, docId)
    if doc.uploaded_by_id != user.id:
        raise AppError(403, "You can only delete documents you uploaded", code="forbidden")
    stored = doc.stored_name
    await db.delete(doc)
    await db.commit()
    delete_file(stored)
    audit("my_document_deleted", actor=user.id, employee=user.employee_id, doc=docId)
    return Response(status_code=204)


# ---- tickets ------------------------------------------------------------------------------
def _attachment_url(a: TicketAttachment) -> str:
    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/api/v1/me/tickets/{a.ticket_id}/attachments/{a.id}"


async def _my_ticket(db, user: CurrentUser, ticket_id: str) -> Ticket:
    t = await _ticket(db, ticket_id)
    if t.employee_id != user.employee_id:
        raise not_found("Ticket")
    return t


def _ensure_open(t: Ticket) -> None:
    if t.status == "Closed":
        raise AppError(409, "This ticket is closed", code="ticket_closed")


@router.get("/me/tickets", response_model=Page[TicketOut])
async def my_tickets(
    db: DB, params: ListQuery, user: SelfDep, status: str | None = Query(None),
):
    """Tickets you raised. `search` matches id, subject and description."""
    return await list_tickets_core(
        db, params, status=status, employee_id=user.employee_id, url_for=_attachment_url
    )


@router.post("/me/tickets", response_model=TicketOut, status_code=201)
async def create_my_ticket(body: MyTicketIn, db: DB, user: SelfDep):
    """You are the requester, the ticket is filed under your department and starts `Open`;
    HR/IT assigns it and may change its priority."""
    emp = await db.get(Employee, user.employee_id)
    ticket = await new_ticket(db, {
        **body.model_dump(), "employee_id": emp.id, "department_id": emp.department_id,
        "assignee_id": None,
    })
    await db.commit()
    audit("my_ticket_created", actor=user.id, ticket=ticket.id)
    return await _ticket_out(db, ticket.id, _attachment_url)


@router.get("/me/tickets/{ticketId}", response_model=TicketOut)
async def get_my_ticket(ticketId: str, db: DB, user: SelfDep):
    await _my_ticket(db, user, ticketId)
    return await _ticket_out(db, ticketId, _attachment_url)


@router.post("/me/tickets/{ticketId}/comments", response_model=CommentOut, status_code=201)
async def comment_on_my_ticket(ticketId: str, body: MyCommentIn, db: DB, user: SelfDep):
    t = await _my_ticket(db, user, ticketId)
    _ensure_open(t)
    c = TicketComment(ticket_id=ticketId, author_id=user.id, message=body.message)
    db.add(c)
    t.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(c)
    return _comment_out(c, await actor_refs(db, {c.author_id}))


@router.post("/me/tickets/{ticketId}/attachments", response_model=AttachmentOut, status_code=201)
async def attach_to_my_ticket(ticketId: str, db: DB, user: SelfDep, file: UploadFile = File(...)):
    t = await _my_ticket(db, user, ticketId)  # 404 before anything is written to disk
    _ensure_open(t)
    stored, size = await save_upload(file)
    a = TicketAttachment(
        ticket_id=ticketId, name=file.filename or stored, stored_name=stored, size_bytes=size,
        uploaded_by_id=user.id,
    )
    db.add(a)
    t.updated_at = datetime.now(UTC)
    try:
        await db.commit()
    except Exception:
        delete_file(stored)
        raise
    return _attachment_out(a, _attachment_url)


async def _my_attachment(db, user: CurrentUser, ticket_id: str, attachment_id: str) -> TicketAttachment:
    await _my_ticket(db, user, ticket_id)
    a = (
        await db.execute(
            select(TicketAttachment).where(
                TicketAttachment.id == attachment_id, TicketAttachment.ticket_id == ticket_id
            )
        )
    ).scalar_one_or_none()
    if a is None:
        raise not_found("Attachment")
    return a


@router.get("/me/tickets/{ticketId}/attachments/{attachmentId}")
async def download_my_attachment(ticketId: str, attachmentId: str, db: DB, user: SelfDep):
    a = await _my_attachment(db, user, ticketId, attachmentId)
    p = path_for(a.stored_name)
    if p is None:
        raise not_found("File")
    return FileResponse(p, filename=a.name)


@router.delete("/me/tickets/{ticketId}/attachments/{attachmentId}", status_code=204)
async def delete_my_attachment(ticketId: str, attachmentId: str, db: DB, user: SelfDep):
    """Only attachments you added yourself."""
    a = await _my_attachment(db, user, ticketId, attachmentId)
    if a.uploaded_by_id != user.id:
        raise AppError(403, "You can only remove attachments you added", code="forbidden")
    stored = a.stored_name
    await db.delete(a)
    await db.commit()
    delete_file(stored)
    return Response(status_code=204)


@router.post("/me/tickets/{ticketId}/rating", response_model=TicketOut)
async def rate_my_ticket(ticketId: str, body: RatingIn, db: DB, user: SelfDep):
    """Rate the support you got (1-5), once the ticket is Resolved or Closed. Can be changed."""
    t = await _my_ticket(db, user, ticketId)
    if t.status not in _CLOSED_TICKET:
        raise AppError(409, "You can rate a ticket once it is resolved", code="ticket_not_resolved")
    t.satisfaction = body.satisfaction
    await db.commit()
    return await _ticket_out(db, ticketId, _attachment_url)


# ---- home summary ---------------------------------------------------------------------------
@router.get("/me/summary", response_model=MeSummaryOut)
async def my_summary(db: DB, user: SelfDep):
    """Everything the landing page needs in one call."""
    me = user.employee_id
    reports = select(Employee.id).where(Employee.manager_id == me)

    async def count(stmt) -> int:
        return (await db.execute(stmt)).scalar_one()

    open_tickets = await count(
        select(func.count()).select_from(Ticket).where(
            Ticket.employee_id == me, Ticket.status.notin_(_CLOSED_TICKET))
    )
    goals = SummaryGoals(
        active=await count(select(func.count()).select_from(Goal).where(
            Goal.employee_id == me, Goal.status.in_(("approved", "in_progress")))),
        proposed=await count(select(func.count()).select_from(Goal).where(
            Goal.employee_id == me, Goal.status == "proposed")),
        awaiting_my_approval=await count(select(func.count()).select_from(Goal).where(
            Goal.employee_id.in_(reports), Goal.status == "proposed")),
    )
    current = (
        await db.execute(
            select(Appraisal)
            .join(AppraisalCycle, AppraisalCycle.id == Appraisal.cycle_id)
            .options(joinedload(Appraisal.cycle))
            .where(Appraisal.employee_id == me, AppraisalCycle.status == "open")
            .order_by(AppraisalCycle.period_start.desc())
            .limit(1)
        )
    ).unique().scalar_one_or_none()
    awaiting_review = await count(
        select(func.count()).select_from(Appraisal)
        .join(AppraisalCycle, AppraisalCycle.id == Appraisal.cycle_id)
        .where(Appraisal.manager_id == me, Appraisal.status == "self_submitted",
               AppraisalCycle.status == "open")
    )
    holidays = (
        await db.execute(
            select(Holiday)
            .join(HolidayCalendar, HolidayCalendar.id == Holiday.calendar_id)
            .where(HolidayCalendar.status == "published", Holiday.date >= today())
            .order_by(Holiday.date, Holiday.id)
            .limit(5)
        )
    ).scalars().all()
    return MeSummaryOut(
        employee_id=me,
        open_tickets=open_tickets,
        goals=goals,
        current_appraisal=None if current is None else SummaryAppraisal(
            id=current.id, cycle=SummaryCycle(id=current.cycle.id, name=current.cycle.name),
            status=current.status, self_due=current.cycle.self_due,
            manager_due=current.cycle.manager_due,
        ),
        appraisals_awaiting_my_review=awaiting_review,
        upcoming_holidays=[
            SummaryHoliday(id=h.id, name=h.name, date=h.date, type=h.type) for h in holidays
        ],
    )
