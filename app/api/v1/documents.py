from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload

from app.api.deps import DB, CurrentUserDep
from app.api.helpers import actor_refs, apply_patch
from app.core.errors import not_found
from app.models.employee import Employee, EmployeeDocument
from app.schemas.common import Ref
from app.schemas.employee import (
    DocEmployee,
    DocumentPatch,
    DocumentsMeta,
    DocumentsResponse,
    EmployeeDocumentGroup,
    EmployeeDocumentOut,
)
from app.storage.local import delete_file, path_for, save_upload

router = APIRouter(tags=["documents"])

DEFAULT_DOC_TYPES = ["ID Proof", "Address Proof", "Offer Letter", "Contract", "Certificate", "Other"]


async def _doc_outs(
    db, docs: list[EmployeeDocument], employees: dict[str, Employee]
) -> list[EmployeeDocumentOut]:
    actors = await actor_refs(db, {d.uploaded_by_id for d in docs})
    return [
        EmployeeDocumentOut(
            id=d.id,
            created_at=d.created_at,
            updated_at=d.updated_at,
            employee_id=d.employee_id,
            employee=Ref(id=d.employee_id, name=employees[d.employee_id].name),
            name=d.name,
            type=d.type,
            size_bytes=d.size_bytes,
            url=d.url,
            uploaded_by_id=d.uploaded_by_id,
            uploaded_by=actors[d.uploaded_by_id],
            shared_with_employee=d.shared_with_employee,
        )
        for d in docs
    ]


async def _get_doc(db, employee_id: str, doc_id: str, populate: bool = False) -> EmployeeDocument:
    stmt = select(EmployeeDocument).where(
        EmployeeDocument.id == doc_id, EmployeeDocument.employee_id == employee_id
    )
    if populate:
        stmt = stmt.execution_options(populate_existing=True)
    d = (await db.execute(stmt)).scalar_one_or_none()
    if d is None:
        raise not_found("Document")
    return d


async def _employee(db, employee_id: str) -> Employee:
    e = await db.get(Employee, employee_id)
    if e is None:
        raise not_found("Employee")
    return e


@router.post(
    "/employees/{employeeId}/documents", response_model=EmployeeDocumentOut, status_code=201
)
async def upload_document(
    employeeId: str,
    db: DB,
    user: CurrentUserDep,
    file: UploadFile = File(...),
    type: str = Form(...),
    name: str | None = Form(None),
    shared_with_employee: bool = Form(False, alias="sharedWithEmployee"),
):
    """`sharedWithEmployee` (default false) makes it visible to the employee in their portal."""
    emp = await _employee(db, employeeId)
    stored, size = await save_upload(file)
    doc = EmployeeDocument(
        employee_id=employeeId,
        name=(name or file.filename or stored),
        type=type,
        size_bytes=size,
        stored_name=stored,
        uploaded_by_id=user.id,
        shared_with_employee=shared_with_employee,
    )
    db.add(doc)
    try:
        await db.flush()
        await db.commit()
    except Exception:
        delete_file(stored)
        raise
    doc = await _get_doc(db, employeeId, doc.id, populate=True)
    return (await _doc_outs(db, [doc], {emp.id: emp}))[0]


@router.get("/employees/{employeeId}/documents", response_model=list[EmployeeDocumentOut])
async def list_employee_documents(employeeId: str, db: DB, _u: CurrentUserDep):
    emp = await _employee(db, employeeId)
    docs = list(
        (
            await db.execute(
                select(EmployeeDocument)
                .where(EmployeeDocument.employee_id == employeeId)
                .order_by(EmployeeDocument.created_at.desc())
            )
        ).scalars()
    )
    return await _doc_outs(db, docs, {emp.id: emp})


@router.get("/employees/{employeeId}/documents/{docId}")
async def download_document(employeeId: str, docId: str, db: DB, _u: CurrentUserDep):
    doc = await _get_doc(db, employeeId, docId)
    p = path_for(doc.stored_name)
    if p is None:
        raise not_found("File")
    return FileResponse(p, filename=doc.name)


@router.patch(
    "/employees/{employeeId}/documents/{docId}", response_model=EmployeeDocumentOut
)
async def update_document(
    employeeId: str, docId: str, body: DocumentPatch, db: DB, _u: CurrentUserDep
):
    """Rename, retype, or share / unshare with the employee (`sharedWithEmployee`)."""
    emp = await _employee(db, employeeId)
    doc = await _get_doc(db, employeeId, docId)
    apply_patch(doc, body.model_dump(exclude_unset=True))
    await db.commit()
    doc = await _get_doc(db, employeeId, docId, populate=True)
    return (await _doc_outs(db, [doc], {emp.id: emp}))[0]


@router.delete("/employees/{employeeId}/documents/{docId}", status_code=204)
async def delete_document(employeeId: str, docId: str, db: DB, _u: CurrentUserDep):
    doc = await _get_doc(db, employeeId, docId)
    stored = doc.stored_name
    await db.delete(doc)
    await db.commit()
    delete_file(stored)
    return Response(status_code=204)


@router.get("/documents/types", response_model=list[str])
async def document_types(db: DB, _u: CurrentUserDep):
    used = set((await db.execute(select(EmployeeDocument.type).distinct())).scalars())
    return sorted(used | set(DEFAULT_DOC_TYPES))


@router.get("/documents", response_model=DocumentsResponse)
async def documents_by_employee(
    db: DB,
    _u: CurrentUserDep,
    search: str | None = Query(None),
    type: str | None = Query(None),
    department_id: str | None = Query(None, alias="departmentId"),
    coverage: str | None = Query(None, pattern="^(has|missing)$"),
):
    """Documents grouped by employee (inactive employees excluded)."""
    stmt = (
        select(Employee)
        .options(joinedload(Employee.department))
        .where(Employee.status != "inactive")
        .order_by(Employee.first_name, Employee.last_name, Employee.id)
    )
    if department_id:
        stmt = stmt.where(Employee.department_id == department_id)
    if search:
        t = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Employee.first_name.ilike(t),
                Employee.last_name.ilike(t),
                Employee.employee_code.ilike(t),
                Employee.email.ilike(t),
            )
        )
    employees = list((await db.execute(stmt)).unique().scalars())

    docs_by_emp: dict[str, list[EmployeeDocument]] = {e.id: [] for e in employees}
    if employees:
        dstmt = (
            select(EmployeeDocument)
            .where(EmployeeDocument.employee_id.in_(docs_by_emp.keys()))
            .order_by(EmployeeDocument.created_at.desc())
        )
        if type:
            dstmt = dstmt.where(EmployeeDocument.type == type)
        for d in (await db.execute(dstmt)).scalars():
            docs_by_emp[d.employee_id].append(d)

    with_docs = sum(1 for e in employees if docs_by_emp[e.id])
    meta = DocumentsMeta(
        total_documents=sum(len(v) for v in docs_by_emp.values()),
        employees=len(employees),
        with_documents=with_docs,
        without_documents=len(employees) - with_docs,
    )

    if coverage == "has":
        employees = [e for e in employees if docs_by_emp[e.id]]
    elif coverage == "missing":
        employees = [e for e in employees if not docs_by_emp[e.id]]

    emp_map = {e.id: e for e in employees}
    all_docs = [d for e in employees for d in docs_by_emp[e.id]]
    outs = {o.id: o for o in await _doc_outs(db, all_docs, emp_map)}
    groups = [
        EmployeeDocumentGroup(
            employee_id=e.id,
            employee=DocEmployee(
                id=e.id,
                name=e.name,
                title=e.title,
                department_id=e.department_id,
                department=Ref(id=e.department.id, name=e.department.name),
            ),
            documents=[outs[d.id] for d in docs_by_emp[e.id]],
        )
        for e in employees
    ]
    return DocumentsResponse(data=groups, meta=meta)
