import heapq
from datetime import date

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import apply_patch, get_or_404, validate_refs
from app.api.v1.candidates import list_candidates_core
from app.core.config import get_settings
from app.core.errors import AppError
from app.models.employee import Employee, employee_skills
from app.models.org import Department
from app.models.recruitment import Candidate, Client, Job, candidate_skills, job_load_options
from app.models.skill import Skill
from app.schemas.common import Page, PageMeta, Ref
from app.schemas.recruitment import (
    CANDIDATE_STATUSES,
    CandidateOut,
    JobIn,
    JobOut,
    JobPatch,
    StatusCount,
    TalentMatch,
)
from app.services.matching import JobCriteria, Person, SkillGroups, SkillIndex, pct, score

router = APIRouter(tags=["jobs"])


async def job_outs(db, jobs: list[Job]) -> list[JobOut]:
    ids = [j.id for j in jobs]
    counts: dict[str, int] = {}
    if ids:
        rows = await db.execute(
            select(Candidate.job_id, func.count()).where(Candidate.job_id.in_(ids)).group_by(Candidate.job_id)
        )
        counts = dict(rows.all())
    for j in jobs:  # transient attribute read by JobOut (from_attributes)
        j.applicant_count = counts.get(j.id, 0)
    return [JobOut.model_validate(j) for j in jobs]


async def list_jobs_core(
    db,
    params: ListParams,
    status: str | None = None,
    client_id: str | None = None,
    department_id: str | None = None,
) -> Page[JobOut]:
    stmt = select(Job).options(*job_load_options())
    if status:
        stmt = stmt.where(Job.status == status)
    if client_id:
        stmt = stmt.where(Job.client_id == client_id)
    if department_id:
        stmt = stmt.where(Job.department_id == department_id)
    rows, meta = await paginate(db, stmt, Job, params, [Job.title, Job.description, Job.location])
    return Page(data=await job_outs(db, rows), meta=meta)


async def _load(db, job_id: str, populate: bool = False) -> Job:
    return await get_or_404(db, Job, job_id, job_load_options(), "Job", populate=populate)


async def _out(db, job_id: str) -> JobOut:
    return (await job_outs(db, [await _load(db, job_id, populate=True)]))[0]


async def _skills(db, ids: list[str]) -> list[Skill]:
    if not ids:
        return []
    return list((await db.execute(select(Skill).where(Skill.id.in_(ids)))).scalars())


@router.get("/jobs", response_model=Page[JobOut])
async def list_jobs(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    status: str | None = Query(None),
    client_id: str | None = Query(None, alias="clientId"),
    department_id: str | None = Query(None, alias="departmentId"),
):
    return await list_jobs_core(db, params, status, client_id, department_id)


@router.post("/jobs", response_model=JobOut, status_code=201)
async def create_job(body: JobIn, db: DB, _u: CurrentUserDep):
    await validate_refs(
        db,
        [
            ("clientId", Client, body.client_id),
            ("departmentId", Department, body.department_id),
            ("skillIds", Skill, body.skill_ids),
        ],
    )
    data = body.model_dump(exclude={"skill_ids", "posted_date"})
    job = Job(**data, posted_date=body.posted_date or date.today())
    job.skills = await _skills(db, body.skill_ids)
    db.add(job)
    await db.flush()
    await db.commit()
    return await _out(db, job.id)


@router.get("/jobs/{jobId}", response_model=JobOut)
async def get_job(jobId: str, db: DB, _u: CurrentUserDep):
    return (await job_outs(db, [await _load(db, jobId)]))[0]


@router.patch("/jobs/{jobId}", response_model=JobOut)
async def update_job(jobId: str, body: JobPatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    job = await _load(db, jobId)
    patch = body.model_dump(exclude_unset=True)
    skill_ids = patch.pop("skill_ids", None)
    await validate_refs(
        db,
        [
            ("clientId", Client, patch.get("client_id")),
            ("departmentId", Department, patch.get("department_id")),
            ("skillIds", Skill, skill_ids),
        ],
    )
    apply_patch(job, patch)
    if skill_ids is not None:
        job.skills = await _skills(db, skill_ids)
    await db.commit()
    return await _out(db, jobId)


@router.post("/jobs/{jobId}/publish", response_model=JobOut)
async def publish_job(jobId: str, db: DB, _u: CurrentUserDep):
    """Opens a Closed or On Hold job for applications (jobs have no separate draft status).

    409 if it is already Open; 422 if `closingDate` is in the past (update it first). A `postedDate`
    in the future is moved to today.
    """
    job = await _load(db, jobId)
    if job.status == "Open":
        raise AppError(409, "Job is already open")
    today = date.today()
    if job.closing_date is not None and job.closing_date < today:
        raise AppError(422, "Validation failed", fields={"closingDate": "is in the past; update it before publishing"})
    job.status = "Open"
    if job.posted_date > today:
        job.posted_date = today
    await db.commit()
    return await _out(db, jobId)


@router.delete("/jobs/{jobId}", status_code=204)
async def delete_job(jobId: str, db: DB, _u: CurrentUserDep):
    job = await get_or_404(db, Job, jobId, label="Job")
    n = await db.scalar(select(func.count()).select_from(Candidate).where(Candidate.job_id == jobId))
    if n:
        raise AppError(409, "Job has candidates; close it instead of deleting")
    await db.delete(job)
    await db.commit()
    return Response(status_code=204)


@router.get("/jobs/{jobId}/applicants", response_model=Page[CandidateOut])
async def job_applicants(jobId: str, db: DB, params: ListQuery, _u: CurrentUserDep):
    await get_or_404(db, Job, jobId, label="Job")
    return await list_candidates_core(db, params, job_id=jobId)


@router.get("/jobs/{jobId}/pipeline", response_model=list[StatusCount])
async def job_pipeline(jobId: str, db: DB, _u: CurrentUserDep):
    await get_or_404(db, Job, jobId, label="Job")
    rows = await db.execute(
        select(Candidate.status, func.count()).where(Candidate.job_id == jobId).group_by(Candidate.status)
    )
    counts = dict(rows.all())
    return [StatusCount(status=s, count=counts.get(s, 0)) for s in CANDIDATE_STATUSES]


def _notice_days(text: str | None) -> int:
    digits = "".join(ch for ch in (text or "") if ch.isdigit())
    return int(digits) if digits else 0


@router.get("/jobs/{jobId}/matches", response_model=Page[TalentMatch])
async def job_matches(jobId: str, db: DB, params: ListQuery, _u: CurrentUserDep):
    """Employees and external candidates ranked by an overall fit score for the job.

    Skills: names and aliases are normalised ("React.js" == "ReactJS"), skill records sharing a token
    are merged by union-find, and each required group is one bit (see app.services.matching). The
    skill link tables are read as posting lists for the job's skills only, so people with no overlap
    are never loaded. The overall score blends skills (50), experience (20), salary vs the job's
    budget (15), notice period vs the job's maximum (10) and location (5); criteria the job doesn't
    specify are skipped and the weights renormalised. Only people matching at least one required
    skill are returned; a job with no required skills has no matches. Candidates who are Rejected or
    already Joined are excluded.
    """
    job = await _load(db, jobId)
    groups = SkillGroups((await db.execute(select(Skill))).scalars())
    index = SkillIndex(job.skills, groups)
    criteria = JobCriteria.of(job)
    company = get_settings().company_name
    results: list[TalentMatch] = []

    def add(mask: int, person: Person, **fields) -> None:
        overall, breakdown = score(criteria, index.ratio(mask), person)
        matched = index.matched(mask)
        results.append(
            TalentMatch(
                job_id=jobId,
                experience=person.experience or 0,
                matched_skill_ids=[s.id for s in matched],
                matched_skills=[Ref(id=s.id, name=s.name) for s in matched],
                match_percentage=overall,
                skill_match_percentage=pct(index.ratio(mask)),
                score_breakdown=breakdown,
                id=f"{jobId}:{fields['subject_id']}",
                **fields,
            )
        )

    async def postings(link, person_col, model, *where) -> dict[str, int]:
        """person id -> skill bitmask, read only from the posting lists of the wanted skills."""
        rows = await db.execute(
            select(person_col, link.c.skill_id)
            .join(model, model.id == person_col)
            .where(link.c.skill_id.in_(wanted), *where)
        )
        masks: dict[str, int] = {}
        for pid, sid in rows.all():
            masks[pid] = masks.get(pid, 0) | index.bit_for(sid)
        return masks

    if wanted := index.wanted_skill_ids():
        emp_masks = await postings(
            employee_skills, employee_skills.c.employee_id, Employee, Employee.status != "inactive"
        )
        if emp_masks:
            for e in (await db.execute(select(Employee).where(Employee.id.in_(emp_masks)))).scalars():
                notice = _notice_days(e.notice_period) if e.notice_period else None
                add(
                    emp_masks[e.id],
                    Person(e.experience, e.current_salary, notice, e.location or e.city),
                    subject_id=e.id,
                    type="Employee",
                    name=e.name,
                    current_company=company,
                    notice_period=notice or 0,
                    current_salary=e.current_salary or 0,
                    expected_salary=e.current_salary or 0,
                    profile_url=f"/employees/{e.id}",
                )

        cand_masks = await postings(
            candidate_skills,
            candidate_skills.c.candidate_id,
            Candidate,
            Candidate.status.notin_(["Rejected", "Joined"]),
        )
        if cand_masks:
            for c in (await db.execute(select(Candidate).where(Candidate.id.in_(cand_masks)))).scalars():
                add(
                    cand_masks[c.id],
                    Person(c.experience, c.expected_ctc, c.notice_period, c.location),
                    subject_id=c.id,
                    type="External Candidate",
                    name=c.name,
                    current_company=c.current_company,
                    notice_period=c.notice_period,
                    current_salary=c.current_ctc,
                    expected_salary=c.expected_ctc,
                    profile_url=f"/recruitment/candidates/{c.id}",
                )

    # Only the requested window is ordered: a heap-based top-k is O(n log k) vs sorting everything.
    start = (params.page - 1) * params.page_size
    window = heapq.nsmallest(
        start + params.page_size,
        results,
        key=lambda m: (-m.match_percentage, -m.skill_match_percentage, m.name.lower(), m.subject_id),
    )
    return Page(
        data=window[start:],
        meta=PageMeta(page=params.page, page_size=params.page_size, total=len(results)),
    )
