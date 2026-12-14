from typing import Literal

from fastapi import APIRouter, Query

from app.api.deps import DB, ListQuery
from app.api.helpers import get_or_404
from app.core.errors import AppError
from app.models.recruitment import Client, Job
from app.schemas.analytics import ClientReport, SupplyDemand
from app.services import analytics as svc

router = APIRouter(tags=["analytics"])

Phase = Literal["applied", "shortlisted", "l1", "l2", "l3", "selected", "joined", "rejected"]


@router.get("/analytics/client-report", response_model=ClientReport)
async def client_report(
    db: DB,
    params: ListQuery,
    client_id: str = Query(..., alias="clientId"),
    job_id: str | None = Query(None, alias="jobId", description="Omit for all requirements"),
    phase: Phase | None = Query(None),
):
    """Candidates of a client with their progress phase.

    Without `jobId` the report spans every requirement (job) of the client; with it, one requirement.
    `summary.byPhase` always counts every phase (ignores `phase`) so the UI can render filter chips.
    """
    client = await get_or_404(db, Client, client_id, label="Client")
    job = None
    if job_id:
        job = await get_or_404(db, Job, job_id, label="Requirement")
        if job.client_id != client.id:
            raise AppError(
                422, "Validation failed", code="validation_error",
                fields={"jobId": "This requirement does not belong to the selected client"},
            )
    return await svc.client_report(db, client, job, phase, params)


@router.get("/analytics/supply-demand", response_model=SupplyDemand)
async def supply_demand(
    db: DB,
    params: ListQuery,
    client_id: str | None = Query(None, alias="clientId"),
    job_status: Literal["Open", "Closed", "On Hold"] | None = Query(None, alias="jobStatus"),
):
    """Per client requirement: positions opened vs candidates we submitted, with totals in `summary`.

    Sortable: clientName, requirementName, positionsOpened, candidatesSubmitted, joined, openGap, jobStatus.
    """
    if client_id:
        await get_or_404(db, Client, client_id, label="Client")
    return await svc.supply_demand(db, client_id, job_status, params)
