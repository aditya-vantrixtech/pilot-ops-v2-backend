from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import apply_patch, get_or_404
from app.api.v1.candidates import list_candidates_core
from app.api.v1.jobs import list_jobs_core
from app.core.errors import AppError
from app.models.recruitment import Candidate, Client, Job
from app.schemas.common import Page
from app.schemas.recruitment import (
    CANDIDATE_STATUSES,
    CandidateOut,
    ClientIn,
    ClientOut,
    ClientPatch,
    ClientStats,
    JobOut,
    StatusCount,
)

router = APIRouter(tags=["clients"])


async def client_outs(db, clients: list[Client]) -> list[ClientOut]:
    ids = [c.id for c in clients]
    jobs: dict[str, int] = {}
    cands: dict[str, int] = {}
    if ids:
        jobs = dict(
            (
                await db.execute(
                    select(Job.client_id, func.count()).where(Job.client_id.in_(ids)).group_by(Job.client_id)
                )
            ).all()
        )
        cands = dict(
            (
                await db.execute(
                    select(Job.client_id, func.count(Candidate.id))
                    .join(Candidate, Candidate.job_id == Job.id)
                    .where(Job.client_id.in_(ids))
                    .group_by(Job.client_id)
                )
            ).all()
        )
    for c in clients:  # transient attributes read by ClientOut (from_attributes)
        c.job_count = jobs.get(c.id, 0)
        c.candidate_count = cands.get(c.id, 0)
    return [ClientOut.model_validate(c) for c in clients]


async def _check_name(db, name: str, exclude_id: str | None = None) -> None:
    stmt = select(Client.id).where(func.lower(Client.name) == name.strip().lower())
    if exclude_id:
        stmt = stmt.where(Client.id != exclude_id)
    if await db.scalar(stmt) is not None:
        raise AppError(409, "Client already exists", fields={"name": "already in use"})


async def _one(db, client_id: str, populate: bool = False) -> ClientOut:
    c = await get_or_404(db, Client, client_id, label="Client", populate=populate)
    return (await client_outs(db, [c]))[0]


async def list_clients_core(
    db, params: ListParams, status: str | None = None
) -> Page[ClientOut]:
    stmt = select(Client)
    if status:
        stmt = stmt.where(Client.status == status)
    rows, meta = await paginate(
        db, stmt, Client, params, [Client.name, Client.industry, Client.contact_person]
    )
    return Page(data=await client_outs(db, rows), meta=meta)


@router.get("/clients", response_model=Page[ClientOut])
async def list_clients(
    db: DB, params: ListQuery, _u: CurrentUserDep, status: str | None = Query(None)
):
    return await list_clients_core(db, params, status=status)


@router.post("/clients", response_model=ClientOut, status_code=201)
async def create_client(body: ClientIn, db: DB, _u: CurrentUserDep):
    await _check_name(db, body.name)
    client = Client(**body.model_dump())
    db.add(client)
    await db.flush()
    await db.commit()
    return await _one(db, client.id, populate=True)


@router.get("/clients/{clientId}", response_model=ClientOut)
async def get_client(clientId: str, db: DB, _u: CurrentUserDep):
    return await _one(db, clientId)


@router.patch("/clients/{clientId}", response_model=ClientOut)
async def update_client(clientId: str, body: ClientPatch, db: DB, _u: CurrentUserDep):  # type: ignore[valid-type]
    client = await get_or_404(db, Client, clientId, label="Client")
    patch = body.model_dump(exclude_unset=True)
    if patch.get("name"):
        await _check_name(db, patch["name"], exclude_id=clientId)
    apply_patch(client, patch)
    await db.commit()
    return await _one(db, clientId, populate=True)


@router.delete("/clients/{clientId}", status_code=204)
async def delete_client(clientId: str, db: DB, _u: CurrentUserDep):
    client = await get_or_404(db, Client, clientId, label="Client")
    n = await db.scalar(select(func.count()).select_from(Job).where(Job.client_id == clientId))
    if n:
        raise AppError(409, "Client has jobs; mark it Inactive instead of deleting")
    await db.delete(client)
    await db.commit()
    return Response(status_code=204)


@router.get("/clients/{clientId}/jobs", response_model=Page[JobOut])
async def client_jobs(clientId: str, db: DB, params: ListQuery, _u: CurrentUserDep):
    await get_or_404(db, Client, clientId, label="Client")
    return await list_jobs_core(db, params, client_id=clientId)


@router.get("/clients/{clientId}/candidates", response_model=Page[CandidateOut])
async def client_candidates(clientId: str, db: DB, params: ListQuery, _u: CurrentUserDep):
    await get_or_404(db, Client, clientId, label="Client")
    return await list_candidates_core(db, params, client_id=clientId)


@router.get("/clients/{clientId}/stats", response_model=ClientStats)
async def client_stats(clientId: str, db: DB, _u: CurrentUserDep):
    await get_or_404(db, Client, clientId, label="Client")
    job_count = await db.scalar(select(func.count()).select_from(Job).where(Job.client_id == clientId))
    open_jobs = await db.scalar(
        select(func.count()).select_from(Job).where(Job.client_id == clientId, Job.status == "Open")
    )
    rows = await db.execute(
        select(Candidate.status, func.count())
        .join(Job, Job.id == Candidate.job_id)
        .where(Job.client_id == clientId)
        .group_by(Candidate.status)
    )
    counts = dict(rows.all())
    return ClientStats(
        job_count=job_count or 0,
        open_job_count=open_jobs or 0,
        candidate_count=sum(counts.values()),
        joined_count=counts.get("Joined", 0),
        pipeline=[StatusCount(status=s, count=counts.get(s, 0)) for s in CANDIDATE_STATUSES],
    )
