from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import actor_refs, apply_patch, get_or_404, validate_refs
from app.api.v1.interviews import list_interviews_core
from app.api.v1.offers import list_offers_core
from app.core.errors import AppError, not_found
from app.models.employee import Employee
from app.models.recruitment import (
    Candidate,
    CandidateDocument,
    CandidateNote,
    Interview,
    Job,
    Offer,
    candidate_load_options,
)
from app.models.skill import Skill
from app.schemas.common import Page
from app.schemas.recruitment import (
    CandidateDocumentOut,
    CandidateIn,
    CandidateOut,
    CandidatePatch,
    CandidateStatusIn,
    DocType,
    InterviewOut,
    NoteIn,
    NoteOut,
    OfferOut,
)
from app.storage.local import delete_file, save_upload

router = APIRouter(tags=["candidates"])


async def candidate_outs(db, candidates: list[Candidate]) -> list[CandidateOut]:
    """Adds resumeDocId/resumeUrl (the newest Resume-type document) to each candidate."""
    ids = [c.id for c in candidates]
    resumes: dict[str, CandidateDocument] = {}
    if ids:
        docs = await db.execute(
            select(CandidateDocument)
            .where(CandidateDocument.candidate_id.in_(ids), CandidateDocument.type == "Resume")
            .order_by(CandidateDocument.created_at.desc(), CandidateDocument.id)
        )
        for d in docs.scalars():
            resumes.setdefault(d.candidate_id, d)
    for c in candidates:  # transient attributes read by CandidateOut (from_attributes)
        r = resumes.get(c.id)
        c.resume_doc_id = r.id if r else None
        c.resume_url = r.url if r else None
    return [CandidateOut.model_validate(c) for c in candidates]


async def list_candidates_core(
    db,
    params: ListParams,
    status: str | None = None,
    job_id: str | None = None,
    recruiter_id: str | None = None,
    source: str | None = None,
    client_id: str | None = None,
) -> Page[CandidateOut]:
    stmt = select(Candidate).options(*candidate_load_options())
    if status:
        stmt = stmt.where(Candidate.status == status)
    if job_id:
        stmt = stmt.where(Candidate.job_id == job_id)
    if recruiter_id:
        stmt = stmt.where(Candidate.recruiter_id == recruiter_id)
    if source:
        stmt = stmt.where(Candidate.source == source)
    if client_id:
        stmt = stmt.where(Candidate.job_id.in_(select(Job.id).where(Job.client_id == client_id)))
    search = [
        Candidate.first_name,
        Candidate.last_name,
        Candidate.email,
        Candidate.current_company,
        Candidate.designation,
    ]
    rows, meta = await paginate(db, stmt, Candidate, params, search)
    return Page(data=await candidate_outs(db, rows), meta=meta)


async def _load(db, candidate_id: str, populate: bool = False) -> Candidate:
    return await get_or_404(
        db, Candidate, candidate_id, candidate_load_options(), "Candidate", populate=populate
    )


async def _out(db, candidate_id: str) -> CandidateOut:
    return (await candidate_outs(db, [await _load(db, candidate_id, populate=True)]))[0]


async def _require(db, candidate_id: str) -> None:
    if await db.scalar(select(Candidate.id).where(Candidate.id == candidate_id)) is None:
        raise not_found("Candidate")


async def _skills(db, ids: list[str]) -> list[Skill]:
    if not ids:
        return []
    return list((await db.execute(select(Skill).where(Skill.id.in_(ids)))).scalars())


# ---- candidates -------------------------------------------------------------
@router.get("/candidates", response_model=Page[CandidateOut])
async def list_candidates(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    status: str | None = Query(None),
    job_id: str | None = Query(None, alias="jobId"),
    recruiter_id: str | None = Query(None, alias="recruiterId"),
    source: str | None = Query(None),
):
    return await list_candidates_core(db, params, status, job_id, recruiter_id, source)


@router.post("/candidates", response_model=CandidateOut, status_code=201)
async def create_candidate(body: CandidateIn, db: DB, _u: CurrentUserDep):
    await validate_refs(
        db,
        [
            ("jobId", Job, body.job_id),
            ("recruiterId", Employee, body.recruiter_id),
            ("referenceId", Employee, body.reference_id),
            ("skillIds", Skill, body.skill_ids),
        ],
    )
    cand = Candidate(**body.model_dump(exclude={"skill_ids"}))
    cand.skills = await _skills(db, body.skill_ids)
    db.add(cand)
    await db.flush()
    await db.commit()
    return await _out(db, cand.id)


@router.get("/candidates/{candidateId}", response_model=CandidateOut)
async def get_candidate(candidateId: str, db: DB, _u: CurrentUserDep):
    return (await candidate_outs(db, [await _load(db, candidateId)]))[0]


@router.patch("/candidates/{candidateId}", response_model=CandidateOut)
async def update_candidate(candidateId: str, body: CandidatePatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    cand = await _load(db, candidateId)
    patch = body.model_dump(exclude_unset=True)
    skill_ids = patch.pop("skill_ids", None)
    await validate_refs(
        db,
        [
            ("jobId", Job, patch.get("job_id")),
            ("recruiterId", Employee, patch.get("recruiter_id")),
            ("referenceId", Employee, patch.get("reference_id")),
            ("skillIds", Skill, skill_ids),
        ],
    )
    apply_patch(cand, patch)
    if skill_ids is not None:
        cand.skills = await _skills(db, skill_ids)
    await db.commit()
    return await _out(db, candidateId)


@router.patch("/candidates/{candidateId}/status", response_model=CandidateOut)
async def update_candidate_status(
    candidateId: str, body: CandidateStatusIn, db: DB, _u: CurrentUserDep
):
    cand = await get_or_404(db, Candidate, candidateId, label="Candidate")
    cand.status = body.status
    await db.commit()
    return await _out(db, candidateId)


@router.delete("/candidates/{candidateId}", status_code=204)
async def delete_candidate(candidateId: str, db: DB, _u: CurrentUserDep):
    """Documents and notes go with the candidate; interviews/offers block deletion (409)."""
    cand = await get_or_404(db, Candidate, candidateId, label="Candidate")
    for model, label in ((Interview, "interviews"), (Offer, "offers")):
        n = await db.scalar(select(func.count()).select_from(model).where(model.candidate_id == candidateId))
        if n:
            raise AppError(409, f"Candidate has {label}; remove or resolve them first")
    stored = list(
        (
            await db.execute(
                select(CandidateDocument.stored_name).where(CandidateDocument.candidate_id == candidateId)
            )
        ).scalars()
    )
    await db.delete(cand)
    await db.commit()
    for s in stored:
        delete_file(s)
    return Response(status_code=204)


# ---- documents --------------------------------------------------------------
async def _doc_outs(db, docs: list[CandidateDocument]) -> list[CandidateDocumentOut]:
    actors = await actor_refs(db, {d.uploaded_by_id for d in docs})
    for d in docs:
        d.uploaded_by = actors[d.uploaded_by_id]
    return [CandidateDocumentOut.model_validate(d) for d in docs]


@router.get("/candidates/{candidateId}/documents", response_model=list[CandidateDocumentOut])
async def list_documents(candidateId: str, db: DB, _u: CurrentUserDep):
    await _require(db, candidateId)
    docs = (
        await db.execute(
            select(CandidateDocument)
            .where(CandidateDocument.candidate_id == candidateId)
            .order_by(CandidateDocument.created_at.desc(), CandidateDocument.id)
        )
    ).scalars()
    return await _doc_outs(db, list(docs))


@router.post(
    "/candidates/{candidateId}/documents", response_model=CandidateDocumentOut, status_code=201
)
async def upload_document(
    candidateId: str,
    db: DB,
    user: CurrentUserDep,
    file: UploadFile = File(...),
    type: DocType = Form(...),
    name: str | None = Form(None),
):
    await _require(db, candidateId)
    stored, size = await save_upload(file)
    doc = CandidateDocument(
        candidate_id=candidateId,
        name=name or file.filename or stored,
        type=type,
        size_bytes=size,
        stored_name=stored,
        uploaded_by_id=user.id,
    )
    db.add(doc)
    try:
        await db.flush()
        await db.commit()
    except Exception:
        delete_file(stored)
        raise
    await db.refresh(doc)
    return (await _doc_outs(db, [doc]))[0]


@router.delete("/candidates/{candidateId}/documents/{docId}", status_code=204)
async def delete_document(candidateId: str, docId: str, db: DB, _u: CurrentUserDep):
    doc = (
        await db.execute(
            select(CandidateDocument).where(
                CandidateDocument.id == docId, CandidateDocument.candidate_id == candidateId
            )
        )
    ).scalar_one_or_none()
    if doc is None:
        raise not_found("Document")
    stored = doc.stored_name
    await db.delete(doc)
    await db.commit()
    delete_file(stored)
    return Response(status_code=204)


# ---- interviews / offers of a candidate ---------------------------------------
@router.get("/candidates/{candidateId}/interviews", response_model=Page[InterviewOut])
async def candidate_interviews(candidateId: str, db: DB, params: ListQuery, _u: CurrentUserDep):
    await _require(db, candidateId)
    return await list_interviews_core(db, params, candidate_id=candidateId)


@router.get("/candidates/{candidateId}/offers", response_model=Page[OfferOut])
async def candidate_offers(candidateId: str, db: DB, params: ListQuery, _u: CurrentUserDep):
    await _require(db, candidateId)
    return await list_offers_core(db, params, candidate_id=candidateId)


# ---- notes (provisional in the spec) -------------------------------------------
async def _note_outs(db, notes: list[CandidateNote]) -> list[NoteOut]:
    actors = await actor_refs(db, {n.author_id for n in notes})
    for n in notes:
        n.author = actors[n.author_id]
    return [NoteOut.model_validate(n) for n in notes]


@router.get("/candidates/{candidateId}/notes", response_model=list[NoteOut])
async def list_notes(candidateId: str, db: DB, _u: CurrentUserDep):
    await _require(db, candidateId)
    notes = (
        await db.execute(
            select(CandidateNote)
            .where(CandidateNote.candidate_id == candidateId)
            .order_by(CandidateNote.created_at.desc(), CandidateNote.id)
        )
    ).scalars()
    return await _note_outs(db, list(notes))


@router.post("/candidates/{candidateId}/notes", response_model=NoteOut, status_code=201)
async def add_note(candidateId: str, body: NoteIn, db: DB, user: CurrentUserDep):
    await _require(db, candidateId)
    note = CandidateNote(candidate_id=candidateId, author_id=user.id, message=body.message)
    db.add(note)
    await db.flush()
    await db.commit()
    await db.refresh(note)
    return (await _note_outs(db, [note]))[0]
