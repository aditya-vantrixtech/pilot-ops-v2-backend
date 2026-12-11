from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from app.api.deps import DB, CurrentUserDep, ListParams, ListQuery, paginate
from app.api.helpers import actor_refs, apply_patch, get_or_404, validate_refs
from app.core.errors import AppError
from app.models.asset import Asset, AssetAssignment, asset_load_options
from app.models.employee import Employee
from app.schemas.asset import (
    AssetAssignmentOut,
    AssetIn,
    AssetOut,
    AssetPatch,
    AssignIn,
)
from app.schemas.common import Page, PageMeta, Ref

router = APIRouter(tags=["assets"])


async def _asset(db, asset_id: str, populate: bool = False) -> Asset:
    return await get_or_404(db, Asset, asset_id, asset_load_options(), "Asset", populate=populate)


async def _open_assignment(db, asset_id: str) -> AssetAssignment | None:
    return (
        await db.execute(
            select(AssetAssignment).where(
                AssetAssignment.asset_id == asset_id, AssetAssignment.returned_at.is_(None)
            )
        )
    ).scalar_one_or_none()


async def _check_serial(db, serial: str, exclude_id: str | None = None) -> None:
    stmt = select(Asset.id).where(Asset.serial_number == serial)
    if exclude_id:
        stmt = stmt.where(Asset.id != exclude_id)
    if await db.scalar(stmt) is not None:
        raise AppError(
            409, "Serial number already exists", fields={"serialNumber": "already in use"}
        )


async def _check_assignable_employee(db, employee_id: str) -> None:
    await validate_refs(db, [("employeeId", Employee, employee_id)])
    status = await db.scalar(select(Employee.status).where(Employee.id == employee_id))
    if status == "inactive":
        raise AppError(422, "Validation failed", fields={"employeeId": "Employee is inactive"})


async def _assign(db, asset: Asset, employee_id: str, by_id: str) -> None:
    """Close any open assignment, open a new one, mark the asset Assigned."""
    current = await _open_assignment(db, asset.id)
    if current is not None:
        if current.employee_id == employee_id:
            asset.status = "Assigned"
            asset.assigned_to_id = employee_id
            return
        current.returned_at = datetime.now(UTC)
        await db.flush()  # free the "one open assignment" slot before inserting the next
    db.add(
        AssetAssignment(
            asset_id=asset.id,
            employee_id=employee_id,
            assigned_at=datetime.now(UTC),
            assigned_by_id=by_id,
        )
    )
    asset.assigned_to_id = employee_id
    asset.status = "Assigned"


async def _unassign(db, asset: Asset, new_status: str = "Available") -> None:
    current = await _open_assignment(db, asset.id)
    if current is not None:
        current.returned_at = datetime.now(UTC)
    asset.assigned_to_id = None
    asset.status = new_status


# ---- collection -------------------------------------------------------------
async def list_assets_core(
    db,
    params: ListParams,
    category: str | None = None,
    status: str | None = None,
    assigned_to_id: str | None = None,
) -> Page[AssetOut]:
    stmt = select(Asset).options(*asset_load_options())
    if category:
        stmt = stmt.where(Asset.category == category)
    if status:
        stmt = stmt.where(Asset.status == status)
    if assigned_to_id:
        stmt = stmt.where(Asset.assigned_to_id == assigned_to_id)
    rows, meta = await paginate(
        db, stmt, Asset, params, [Asset.name, Asset.serial_number, Asset.brand, Asset.model]
    )
    return Page(data=[AssetOut.model_validate(r) for r in rows], meta=meta)


@router.get("/assets", response_model=Page[AssetOut])
async def list_assets(
    db: DB,
    params: ListQuery,
    _u: CurrentUserDep,
    category: str | None = Query(None),
    status: str | None = Query(None),
    assigned_to_id: str | None = Query(None, alias="assignedToId"),
):
    return await list_assets_core(db, params, category=category, status=status, assigned_to_id=assigned_to_id)


# Declared before /assets/{assetId} so "expiring" is not read as an id.
@router.get("/assets/expiring", response_model=Page[AssetOut])
async def expiring_assets(
    db: DB,
    _u: CurrentUserDep,
    days: int = Query(365, ge=1, le=3650),
    limit: int = Query(5, ge=1, le=100),
):
    """Warranties expiring from today through today + `days` (Retired assets excluded), soonest first."""
    today = date.today()
    cond = (
        Asset.warranty_expiry >= today,
        Asset.warranty_expiry <= today + timedelta(days=days),
        Asset.status != "Retired",
    )
    total = await db.scalar(select(func.count()).select_from(Asset).where(*cond))
    rows = (
        (
            await db.execute(
                select(Asset)
                .options(*asset_load_options())
                .where(*cond)
                .order_by(Asset.warranty_expiry, Asset.id)
                .limit(limit)
            )
        )
        .unique()
        .scalars()
    )
    return Page(
        data=[AssetOut.model_validate(r) for r in rows],
        meta=PageMeta(page=1, page_size=limit, total=total or 0),
    )


@router.post("/assets", response_model=AssetOut, status_code=201)
async def create_asset(body: AssetIn, db: DB, user: CurrentUserDep):
    if body.status == "Assigned" and not body.assigned_to_id:
        raise AppError(422, "Validation failed", fields={"assignedToId": "required when status is Assigned"})
    if body.assigned_to_id and body.status in ("Retired", "In Repair"):
        raise AppError(422, "Validation failed", fields={"status": f"cannot be {body.status} while assigned"})
    await _check_serial(db, body.serial_number)
    if body.assigned_to_id:
        await _check_assignable_employee(db, body.assigned_to_id)

    data = body.model_dump(exclude={"assigned_to_id", "status"})
    asset = Asset(**data, status="Assigned" if body.assigned_to_id else body.status)
    db.add(asset)
    await db.flush()
    if body.assigned_to_id:
        await _assign(db, asset, body.assigned_to_id, user.id)
    await db.commit()
    return await _asset(db, asset.id, populate=True)


@router.get("/assets/{assetId}", response_model=AssetOut)
async def get_asset(assetId: str, db: DB, _u: CurrentUserDep):
    return await _asset(db, assetId)


@router.patch("/assets/{assetId}", response_model=AssetOut)
async def update_asset(assetId: str, body: AssetPatch, db: DB, user: CurrentUserDep):  # type: ignore[valid-type]
    """Keeps `assignedToId` and `status` consistent: assigned <=> status "Assigned"."""
    asset = await _asset(db, assetId)
    patch = body.model_dump(exclude_unset=True)
    assignee_in_patch = "assigned_to_id" in patch
    new_assignee = patch.pop("assigned_to_id", None)
    new_status = patch.pop("status", None)

    if "serial_number" in patch and patch["serial_number"] != asset.serial_number:
        await _check_serial(db, patch["serial_number"], exclude_id=assetId)
    apply_patch(asset, patch)

    if assignee_in_patch and new_assignee:
        if new_status is not None and new_status != "Assigned":
            raise AppError(422, "Validation failed", fields={"status": "must be Assigned when assignedToId is set"})
        await _check_assignable_employee(db, new_assignee)
        await _assign(db, asset, new_assignee, user.id)
    elif assignee_in_patch:  # explicit null -> unassign
        await _unassign(db, asset, new_status if new_status not in (None, "Assigned") else "Available")
    elif new_status is not None:
        if new_status == "Assigned" and not asset.assigned_to_id:
            raise AppError(422, "Validation failed", fields={"status": "use assignedToId (or /assign) to assign an asset"})
        if new_status != "Assigned" and asset.assigned_to_id:
            await _unassign(db, asset, new_status)  # leaving "Assigned" returns the asset
        else:
            asset.status = new_status
    await db.commit()
    return await _asset(db, assetId, populate=True)


@router.delete("/assets/{assetId}", status_code=204)
async def delete_asset(assetId: str, db: DB, _u: CurrentUserDep):
    asset = await get_or_404(db, Asset, assetId, label="Asset")
    if asset.assigned_to_id:
        raise AppError(409, "Asset is assigned; unassign it before deleting")
    await db.delete(asset)
    await db.commit()
    return Response(status_code=204)


# ---- assignment -------------------------------------------------------------
@router.post("/assets/{assetId}/assign", response_model=AssetOut)
async def assign_asset(assetId: str, body: AssignIn, db: DB, user: CurrentUserDep):
    asset = await _asset(db, assetId)
    if asset.status in ("Retired", "In Repair"):
        raise AppError(409, f"Asset is {asset.status} and cannot be assigned")
    await _check_assignable_employee(db, body.employee_id)
    await _assign(db, asset, body.employee_id, user.id)
    await db.commit()
    return await _asset(db, assetId, populate=True)


@router.post("/assets/{assetId}/unassign", response_model=AssetOut)
async def unassign_asset(assetId: str, db: DB, _u: CurrentUserDep):
    asset = await _asset(db, assetId)
    if not asset.assigned_to_id:
        raise AppError(409, "Asset is not assigned")
    await _unassign(db, asset)
    await db.commit()
    return await _asset(db, assetId, populate=True)


@router.get("/assets/{assetId}/history", response_model=Page[AssetAssignmentOut])
async def asset_history(assetId: str, db: DB, params: ListQuery, _u: CurrentUserDep):
    await get_or_404(db, Asset, assetId, label="Asset")
    stmt = (
        select(AssetAssignment)
        .options(joinedload(AssetAssignment.employee))
        .where(AssetAssignment.asset_id == assetId)
    )
    params.sort = "-assignedAt" if params.sort == "-createdAt" else params.sort
    rows, meta = await paginate(db, stmt, AssetAssignment, params)
    actors = await actor_refs(db, {r.assigned_by_id for r in rows})
    data = [
        AssetAssignmentOut(
            id=r.id,
            asset_id=r.asset_id,
            employee_id=r.employee_id,
            employee=Ref(id=r.employee.id, name=r.employee.name),
            assigned_at=r.assigned_at,
            returned_at=r.returned_at,
            assigned_by_id=r.assigned_by_id,
            assigned_by=actors[r.assigned_by_id],
        )
        for r in rows
    ]
    return Page(data=data, meta=meta)
