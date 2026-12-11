from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import apply_patch, get_or_404, validate_refs
from app.core.errors import AppError
from app.models.employee import Employee
from app.models.recruitment import Candidate, Job, Offer, offer_load_options
from app.schemas.common import Page
from app.schemas.recruitment import (
    OFFER_STATUSES,
    OfferIn,
    OfferOut,
    OfferPatch,
    OfferStats,
    StatusCount,
)

router = APIRouter(tags=["offers"])

# Status changes allowed through PATCH (Draft -> Released goes through POST .../release).
DECIDABLE_FROM = {"Released"}


async def list_offers_core(
    db,
    params: ListParams,
    status: str | None = None,
    candidate_id: str | None = None,
    job_id: str | None = None,
) -> Page[OfferOut]:
    stmt = select(Offer).options(*offer_load_options())
    if status:
        stmt = stmt.where(Offer.status == status)
    if candidate_id:
        stmt = stmt.where(Offer.candidate_id == candidate_id)
    if job_id:
        stmt = stmt.where(Offer.job_id == job_id)
    rows, meta = await paginate(db, stmt, Offer, params)
    return Page(data=[OfferOut.model_validate(r) for r in rows], meta=meta)


async def _load(db, offer_id: str, populate: bool = False) -> Offer:
    return await get_or_404(db, Offer, offer_id, offer_load_options(), "Offer", populate=populate)


def _check_dates(offer_date, expiry_date) -> None:
    if expiry_date < offer_date:
        raise AppError(422, "Validation failed", fields={"expiryDate": "must be on or after offerDate"})


@router.get("/offers", response_model=Page[OfferOut])
async def list_offers(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    status: str | None = Query(None),
    candidate_id: str | None = Query(None, alias="candidateId"),
    job_id: str | None = Query(None, alias="jobId"),
):
    return await list_offers_core(db, params, status, candidate_id, job_id)


# Declared before /offers/{offerId} so "stats" is not read as an id.
@router.get("/offers/stats", response_model=OfferStats)
async def offer_stats(db: DB, _u: CurrentUserDep):
    """acceptanceRate = Accepted / (Accepted + Rejected + Expired); null until an offer is decided."""
    counts = dict((await db.execute(select(Offer.status, func.count()).group_by(Offer.status))).all())
    decided = sum(counts.get(s, 0) for s in ("Accepted", "Rejected", "Expired"))
    return OfferStats(
        total=sum(counts.values()),
        by_status=[StatusCount(status=s, count=counts.get(s, 0)) for s in OFFER_STATUSES],
        acceptance_rate=round(counts.get("Accepted", 0) / decided, 4) if decided else None,
    )


@router.post("/offers", response_model=OfferOut, status_code=201)
async def create_offer(body: OfferIn, db: DB, _u: CurrentUserDep):
    """Always created as Draft."""
    await validate_refs(
        db,
        [
            ("candidateId", Candidate, body.candidate_id),
            ("jobId", Job, body.job_id),
            ("approvedById", Employee, body.approved_by_id),
        ],
    )
    _check_dates(body.offer_date, body.expiry_date)
    offer = Offer(**body.model_dump(), status="Draft")
    db.add(offer)
    await db.flush()
    await db.commit()
    return await _load(db, offer.id, populate=True)


@router.get("/offers/{offerId}", response_model=OfferOut)
async def get_offer(offerId: str, db: DB, _u: CurrentUserDep):
    return await _load(db, offerId)


@router.patch("/offers/{offerId}", response_model=OfferOut)
async def update_offer(offerId: str, body: OfferPatch, db: DB, _u: CurrentUserDep):
    """Accept / reject / expire a Released offer. Terms (CTC, dates, approver) only change in Draft."""
    offer = await _load(db, offerId)
    patch = body.model_dump(exclude_unset=True)
    new_status = patch.pop("status", None)

    if new_status is not None and new_status != offer.status:
        if offer.status not in DECIDABLE_FROM:
            raise AppError(409, f"Offer is {offer.status}; only a Released offer can be {new_status.lower()}")
    terms = set(patch) - {"remarks"}
    if terms and offer.status != "Draft":
        raise AppError(409, f"Offer is {offer.status}; only remarks can change after it is released")

    await validate_refs(db, [("approvedById", Employee, patch.get("approved_by_id"))])
    _check_dates(patch.get("offer_date", offer.offer_date), patch.get("expiry_date", offer.expiry_date))
    apply_patch(offer, patch)
    if new_status is not None:
        offer.status = new_status
    await db.commit()
    return await _load(db, offerId, populate=True)


@router.post("/offers/{offerId}/release", response_model=OfferOut)
async def release_offer(offerId: str, db: DB, _u: CurrentUserDep):
    offer = await _load(db, offerId)
    if offer.status != "Draft":
        raise AppError(409, f"Offer is {offer.status}; only a Draft offer can be released")
    offer.status = "Released"
    await db.commit()
    return await _load(db, offerId, populate=True)
