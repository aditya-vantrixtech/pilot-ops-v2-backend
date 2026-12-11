from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Query, Response
from sqlalchemy import select

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import apply_patch, get_or_404, validate_refs
from app.core.errors import AppError
from app.models.employee import Employee
from app.models.recruitment import Candidate, Interview, Job, interview_load_options
from app.schemas.common import Page
from app.schemas.recruitment import InterviewIn, InterviewOut, InterviewPatch

router = APIRouter(tags=["interviews"])


def _bound(value: str | None, field: str, end: bool) -> datetime | None:
    """Parse a date (YYYY-MM-DD) or datetime. A date as `to` is inclusive of the whole day."""
    if not value:
        return None
    try:
        if len(value) == 10:
            d = date.fromisoformat(value)
            dt = datetime(d.year, d.month, d.day, tzinfo=UTC)
            return dt + timedelta(days=1) if end else dt
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        raise AppError(422, "Validation failed", fields={field: "must be YYYY-MM-DD or ISO datetime"}) from None


async def list_interviews_core(
    db,
    params: ListParams,
    candidate_id: str | None = None,
    job_id: str | None = None,
    status: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> Page[InterviewOut]:
    stmt = select(Interview).options(*interview_load_options())
    if candidate_id:
        stmt = stmt.where(Interview.candidate_id == candidate_id)
    if job_id:
        stmt = stmt.where(Interview.job_id == job_id)
    if status:
        stmt = stmt.where(Interview.status == status)
    lo, hi = _bound(start, "from", False), _bound(end, "to", True)
    if lo:
        stmt = stmt.where(Interview.scheduled_at >= lo)
    if hi:
        # a plain datetime `to` is inclusive, a date `to` was already moved to the next midnight
        stmt = stmt.where(Interview.scheduled_at < hi if end and len(end) == 10 else Interview.scheduled_at <= hi)
    rows, meta = await paginate(db, stmt, Interview, params)
    return Page(data=[InterviewOut.model_validate(r) for r in rows], meta=meta)


async def _load(db, interview_id: str, populate: bool = False) -> Interview:
    return await get_or_404(
        db, Interview, interview_id, interview_load_options(), "Interview", populate=populate
    )


@router.get("/interviews", response_model=Page[InterviewOut])
async def list_interviews(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    candidate_id: str | None = Query(None, alias="candidateId"),
    job_id: str | None = Query(None, alias="jobId"),
    status: str | None = Query(None),
    start: str | None = Query(None, alias="from"),
    end: str | None = Query(None, alias="to"),
):
    """`from` / `to` accept YYYY-MM-DD or an ISO datetime; a date-only `to` includes that whole day."""
    return await list_interviews_core(db, params, candidate_id, job_id, status, start, end)


@router.post("/interviews", response_model=InterviewOut, status_code=201)
async def create_interview(body: InterviewIn, db: DB, _u: CurrentUserDep):
    await validate_refs(
        db,
        [
            ("candidateId", Candidate, body.candidate_id),
            ("jobId", Job, body.job_id),
            ("interviewerId", Employee, body.interviewer_id),
        ],
    )
    iv = Interview(**body.model_dump(), status="Scheduled")
    db.add(iv)
    await db.flush()
    await db.commit()
    return await _load(db, iv.id, populate=True)


@router.get("/interviews/{interviewId}", response_model=InterviewOut)
async def get_interview(interviewId: str, db: DB, _u: CurrentUserDep):
    return await _load(db, interviewId)


@router.patch("/interviews/{interviewId}", response_model=InterviewOut)
async def update_interview(interviewId: str, body: InterviewPatch, db: DB, _u: CurrentUserDep):
    """Reschedule, cancel, feedback, rating.

    Changing scheduledAt on a Scheduled interview marks it Rescheduled. Moving a Completed or
    Cancelled interview needs an explicit status.
    """
    iv = await _load(db, interviewId)
    patch = body.model_dump(exclude_unset=True)
    await validate_refs(db, [("interviewerId", Employee, patch.get("interviewer_id"))])
    new_time = patch.get("scheduled_at")
    if new_time is not None and new_time != iv.scheduled_at and "status" not in patch:
        if iv.status in ("Completed", "Cancelled"):
            raise AppError(409, f"Interview is {iv.status}; set a status to reschedule it")
        patch["status"] = "Rescheduled"
    apply_patch(iv, patch)
    await db.commit()
    return await _load(db, interviewId, populate=True)


@router.delete("/interviews/{interviewId}", status_code=204)
async def delete_interview(interviewId: str, db: DB, _u: CurrentUserDep):
    await db.delete(await get_or_404(db, Interview, interviewId, label="Interview"))
    await db.commit()
    return Response(status_code=204)
