from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import apply_patch, get_or_404
from app.core.errors import AppError
from app.models.employee import employee_skills
from app.models.recruitment import candidate_skills, job_skills
from app.models.skill import Skill
from app.schemas.common import Page
from app.schemas.recruitment import SkillIn, SkillOut, SkillPatch

router = APIRouter(tags=["skills"])


async def _count_map(db, table, ids: list[str]) -> dict[str, int]:
    if not ids:
        return {}
    col = table.c.skill_id
    rows = await db.execute(select(col, func.count()).where(col.in_(ids)).group_by(col))
    return dict(rows.all())


async def skill_outs(db, skills: list[Skill]) -> list[SkillOut]:
    ids = [s.id for s in skills]
    cands = await _count_map(db, candidate_skills, ids)
    jobs = await _count_map(db, job_skills, ids)
    for s in skills:  # transient attributes read by SkillOut (from_attributes)
        s.candidate_count = cands.get(s.id, 0)
        s.job_count = jobs.get(s.id, 0)
    return [SkillOut.model_validate(s) for s in skills]


async def _check_name(db, name: str, exclude_id: str | None = None) -> None:
    stmt = select(Skill.id).where(func.lower(Skill.name) == name.strip().lower())
    if exclude_id:
        stmt = stmt.where(Skill.id != exclude_id)
    if await db.scalar(stmt) is not None:
        raise AppError(409, "Skill already exists", fields={"name": "already in use"})


async def list_skills_core(
    db,
    params: ListParams,
    status: str | None = None,
    category: str | None = None,
) -> Page[SkillOut]:
    stmt = select(Skill)
    if status:
        stmt = stmt.where(Skill.status == status)
    if category:
        stmt = stmt.where(Skill.category == category)
    rows, meta = await paginate(db, stmt, Skill, params, [Skill.name, Skill.category, Skill.description])
    return Page(data=await skill_outs(db, rows), meta=meta)


@router.get("/skills", response_model=Page[SkillOut])
async def list_skills(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    status: str | None = Query(None),
    category: str | None = Query(None),
):
    return await list_skills_core(db, params, status=status, category=category)


@router.post("/skills", response_model=SkillOut, status_code=201)
async def create_skill(body: SkillIn, db: DB, _u: CurrentUserDep):
    await _check_name(db, body.name)
    skill = Skill(**body.model_dump())
    db.add(skill)
    await db.flush()
    await db.commit()
    return (await skill_outs(db, [await get_or_404(db, Skill, skill.id, populate=True)]))[0]


@router.get("/skills/{skillId}", response_model=SkillOut)
async def get_skill(skillId: str, db: DB, _u: CurrentUserDep):
    return (await skill_outs(db, [await get_or_404(db, Skill, skillId, label="Skill")]))[0]


@router.patch("/skills/{skillId}", response_model=SkillOut)
async def update_skill(skillId: str, body: SkillPatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    skill = await get_or_404(db, Skill, skillId, label="Skill")
    patch = body.model_dump(exclude_unset=True)
    if patch.get("name"):
        await _check_name(db, patch["name"], exclude_id=skillId)
    apply_patch(skill, patch)
    await db.commit()
    return (await skill_outs(db, [await get_or_404(db, Skill, skillId, populate=True)]))[0]


@router.delete("/skills/{skillId}", status_code=204)
async def delete_skill(skillId: str, db: DB, _u: CurrentUserDep):
    skill = await get_or_404(db, Skill, skillId, label="Skill")
    used = 0
    for table in (candidate_skills, job_skills, employee_skills):
        used += await db.scalar(
            select(func.count()).select_from(table).where(table.c.skill_id == skillId)
        )
    if used:
        raise AppError(409, "Skill is in use by candidates, jobs or employees; deactivate it instead")
    await db.delete(skill)
    await db.commit()
    return Response(status_code=204)
