from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select

from app.api.deps import DB, ListQuery, paginate, require_permission
from app.api.helpers import get_or_404
from app.core.audit import audit
from app.core.errors import AppError
from app.core.permissions import ALL_PERMISSION_SET, ALL_PERMISSIONS
from app.models.user import Role, User
from app.schemas.common import Page
from app.schemas.user import RoleIn, RoleOut, RolePatch

router = APIRouter(tags=["roles"])
_ORDER = {p: i for i, p in enumerate(ALL_PERMISSIONS)}
_SORT = {"name", "description", "isSystem", "createdAt", "updatedAt"}


def _clean_permissions(keys: list[str]) -> list[str]:
    unknown = sorted({k for k in keys if k not in ALL_PERMISSION_SET})
    if unknown:
        raise AppError(
            422, "Validation failed", code="validation_error",
            fields={"permissions": f"Unknown permission keys: {', '.join(unknown)}"},
        )
    return sorted(set(keys), key=_ORDER.__getitem__)


async def _user_counts(db, ids: list[str]) -> dict[str, int]:
    if not ids:
        return {}
    rows = await db.execute(
        select(User.role_id, func.count()).where(User.role_id.in_(ids)).group_by(User.role_id)
    )
    return dict(rows.all())


def _out(role: Role, count: int) -> RoleOut:
    return RoleOut(
        id=role.id, name=role.name, description=role.description,
        permissions=role.effective_permissions if role.is_super_admin else role.permissions,
        is_system=role.is_system, user_count=count,
        created_at=role.created_at, updated_at=role.updated_at,
    )


async def _out_one(db, role_id: str) -> RoleOut:
    role = await get_or_404(db, Role, role_id, label="Role", populate=True)
    return _out(role, (await _user_counts(db, [role_id])).get(role_id, 0))


async def _ensure_name_free(db, name: str, exclude_id: str | None = None) -> None:
    stmt = select(Role.id).where(func.lower(Role.name) == name.lower())
    if exclude_id:
        stmt = stmt.where(Role.id != exclude_id)
    if (await db.execute(stmt)).first():
        raise AppError(
            409, "A role with this name already exists", code="conflict",
            fields={"name": "A role with this name already exists"},
        )


@router.get(
    "/roles", response_model=Page[RoleOut], dependencies=[Depends(require_permission("roles:view"))]
)
async def list_roles(db: DB, params: ListQuery):
    rows, meta = await paginate(db, select(Role), Role, params, [Role.name], _SORT)
    counts = await _user_counts(db, [r.id for r in rows])
    return Page(data=[_out(r, counts.get(r.id, 0)) for r in rows], meta=meta)


@router.get(
    "/roles/{roleId}", response_model=RoleOut, dependencies=[Depends(require_permission("roles:view"))]
)
async def get_role(roleId: str, db: DB):
    return await _out_one(db, roleId)


@router.post("/roles", response_model=RoleOut, status_code=201)
async def create_role(
    body: RoleIn, db: DB, actor=Depends(require_permission("roles:create"))
):
    perms = _clean_permissions(body.permissions)
    await _ensure_name_free(db, body.name)
    role = Role(name=body.name, description=body.description, permissions=perms, is_system=False)
    db.add(role)
    await db.commit()
    audit("role_created", actor=actor.id, role=role.id, name=role.name)
    return await _out_one(db, role.id)


@router.patch("/roles/{roleId}", response_model=RoleOut)
async def update_role(
    roleId: str, body: RolePatch, db: DB, actor=Depends(require_permission("roles:edit"))
):
    role = await get_or_404(db, Role, roleId, label="Role")
    patch = body.model_dump(exclude_unset=True)
    nulls = {k: "cannot be null" for k in ("name", "permissions") if k in patch and patch[k] is None}
    if nulls:
        raise AppError(422, "Validation failed", code="validation_error", fields=nulls)
    perms = _clean_permissions(patch["permissions"]) if "permissions" in patch else None
    if role.is_system:
        renames = "name" in patch and patch["name"] != role.name
        repermits = perms is not None and set(perms) != set(role.effective_permissions)
        if renames or repermits:
            raise AppError(
                409, "System roles cannot be renamed or have their permissions changed",
                code="system_role_protected",
            )
    if "name" in patch and patch["name"].lower() != role.name.lower():
        await _ensure_name_free(db, patch["name"], role.id)
    changed = []
    if "name" in patch and patch["name"] != role.name:
        role.name = patch["name"]
        changed.append("name")
    if "description" in patch and patch["description"] is not None:
        role.description = patch["description"]
        changed.append("description")
    if perms is not None and not role.is_system:
        if perms != role.permissions:
            changed.append("permissions")
        role.permissions = perms
    await db.commit()
    audit("role_updated", actor=actor.id, role=role.id, changed=",".join(changed) or None)
    return await _out_one(db, role.id)


@router.delete("/roles/{roleId}", status_code=204)
async def delete_role(roleId: str, db: DB, actor=Depends(require_permission("roles:delete"))):
    role = await get_or_404(db, Role, roleId, label="Role")
    if role.is_system:
        raise AppError(409, "System roles cannot be deleted", code="system_role_protected")
    n = (await _user_counts(db, [role.id])).get(role.id, 0)
    if n:
        raise AppError(
            409, f"Role is assigned to {n} user(s); reassign them first", code="role_in_use"
        )
    await db.delete(role)
    await db.commit()
    audit("role_deleted", actor=actor.id, role=roleId, name=role.name)
    return Response(status_code=204)
