import asyncio
import re
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DB, ListQuery, paginate, require_permission
from app.api.helpers import field_error, get_or_404, validate_refs
from app.core.audit import audit
from app.core.errors import AppError
from app.core.permissions import EMPLOYEE_ROLE_ID, SUPER_ADMIN_ROLE_ID
from app.core.security import hash_password
from app.core.session import revoke_user_sessions
from app.models.employee import Employee
from app.models.user import Role, User
from app.schemas.common import CurrentUser, Page
from app.schemas.portal import (
    ProvisionedUser,
    ProvisionIn,
    ProvisionOut,
    ProvisionSkipped,
)
from app.schemas.user import ResetPasswordIn, UserIn, UserOut, UserPatch
from app.services.csv_io import csv_response
from app.services.provisioning import (
    MAX_PER_CALL,
    generate_password,
    pick_username,
)

router = APIRouter(tags=["users"])
_SORT = {"username", "name", "email", "status", "roleId", "lastLoginAt", "createdAt", "updatedAt"}


def _super_admin_required() -> AppError:
    return AppError(
        403, "Only a Super Admin can assign or modify the Super Admin role",
        code="super_admin_required",
    )


async def _load(db, user_id: str, *, populate: bool = False) -> User:
    return await get_or_404(db, User, user_id, label="User", populate=populate)


def _guard_super_admin_target(actor: CurrentUser, target: User) -> None:
    if target.role_id == SUPER_ADMIN_ROLE_ID and actor.role_id != SUPER_ADMIN_ROLE_ID:
        raise _super_admin_required()


async def _ensure_not_last_super_admin(db, target: User, *, stays_active_super_admin: bool) -> None:
    """409 if this change would leave zero active Super Admins."""
    if not (target.role_id == SUPER_ADMIN_ROLE_ID and target.status == "active"):
        return  # target is not currently counted
    if stays_active_super_admin:
        return
    # lock the active Super Admin rows so two concurrent demotions cannot both pass
    ids = (
        await db.execute(
            select(User.id)
            .where(User.role_id == SUPER_ADMIN_ROLE_ID, User.status == "active")
            .with_for_update()
        )
    ).scalars().all()
    if not set(ids) - {target.id}:
        raise AppError(
            409, "This would leave the system without an active Super Admin",
            code="last_super_admin",
        )


async def _ensure_unique(db, *, username: str | None, email: str | None, exclude: str | None = None):
    fields: dict[str, str] = {}
    for field, col, val in (("username", User.username, username), ("email", User.email, email)):
        if val is None:
            continue
        stmt = select(User.id).where(func.lower(col) == val.lower())
        if exclude:
            stmt = stmt.where(User.id != exclude)
        if (await db.execute(stmt)).first():
            fields[field] = f"This {field} is already in use"
    if fields:
        raise AppError(409, "Username or email already in use", code="conflict", fields=fields)


async def _require_role(db, role_id: str) -> Role:
    role = await db.get(Role, role_id)
    if role is None:
        raise AppError(
            422, "Validation failed", code="validation_error",
            fields={"roleId": f"Role not found: {role_id}"},
        )
    return role


@router.get(
    "/users", response_model=Page[UserOut], dependencies=[Depends(require_permission("users:view"))]
)
async def list_users(
    db: DB,
    params: ListQuery,
    role_id: str | None = Query(None, alias="roleId"),
    status: str | None = Query(None),
):
    stmt = select(User)
    if role_id:
        stmt = stmt.where(User.role_id == role_id)
    if status:
        stmt = stmt.where(User.status == status)
    rows, meta = await paginate(
        db, stmt, User, params, [User.username, User.name, User.email], _SORT
    )
    return Page(data=[UserOut.model_validate(r) for r in rows], meta=meta)


@router.get(
    "/users/{userId}", response_model=UserOut, dependencies=[Depends(require_permission("users:view"))]
)
async def get_user(userId: str, db: DB):
    return await _load(db, userId)


@router.post("/users", response_model=UserOut, status_code=201)
async def create_user(body: UserIn, db: DB, actor=Depends(require_permission("users:create"))):
    role = await _require_role(db, body.role_id)
    await validate_refs(db, [("employeeId", Employee, body.employee_id)])
    if role.id == SUPER_ADMIN_ROLE_ID and actor.role_id != SUPER_ADMIN_ROLE_ID:
        raise _super_admin_required()
    await _ensure_unique(db, username=body.username, email=body.email)
    user = User(
        username=body.username, name=body.name, email=body.email, role_id=role.id,
        status=body.status, employee_id=body.employee_id,
        must_change_password=body.must_change_password,
        password_hash=await hash_password(body.password),
    )
    db.add(user)
    await db.commit()
    audit("user_created", actor=actor.id, user=user.id, username=user.username, role=role.id)
    return await _load(db, user.id, populate=True)


@router.patch("/users/{userId}", response_model=UserOut)
async def update_user(
    userId: str, body: UserPatch, db: DB, actor=Depends(require_permission("users:edit"))
):
    user = await _load(db, userId)
    patch = body.model_dump(exclude_unset=True)
    nulls = {
        _camel: "cannot be null"
        for k, _camel in (("name", "name"), ("role_id", "roleId"), ("status", "status"))
        if k in patch and patch[k] is None
    }
    if nulls:
        raise AppError(422, "Validation failed", code="validation_error", fields=nulls)

    _guard_super_admin_target(actor, user)  # also covers demoting a Super Admin
    new_role_id = patch.get("role_id", user.role_id)
    if "role_id" in patch and new_role_id != user.role_id:
        await _require_role(db, new_role_id)
        if new_role_id == SUPER_ADMIN_ROLE_ID and actor.role_id != SUPER_ADMIN_ROLE_ID:
            raise _super_admin_required()
    new_status = patch.get("status", user.status)
    if new_status == "disabled" and user.status != "disabled" and user.id == actor.id:
        raise AppError(409, "You cannot disable your own account", code="cannot_modify_self")
    if "employee_id" in patch:
        await validate_refs(db, [("employeeId", Employee, patch["employee_id"])])
    if "email" in patch and patch["email"] is not None:
        await _ensure_unique(db, username=None, email=patch["email"], exclude=user.id)

    await _ensure_not_last_super_admin(
        db, user,
        stays_active_super_admin=(new_role_id == SUPER_ADMIN_ROLE_ID and new_status == "active"),
    )

    changed = []
    for k, v in patch.items():
        if getattr(user, k) != v:
            setattr(user, k, v)
            changed.append(k)
    if "status" in changed and new_status == "disabled":
        user.password_changed_at = datetime.now(UTC)  # also cut off any outstanding token
        await revoke_user_sessions(db, user.id)
    await db.commit()
    audit("user_updated", actor=actor.id, user=user.id, changed=",".join(changed) or None)
    return await _load(db, user.id, populate=True)


@router.delete("/users/{userId}", status_code=204)
async def delete_user(userId: str, db: DB, actor=Depends(require_permission("users:delete"))):
    user = await _load(db, userId)
    if user.id == actor.id:
        raise AppError(409, "You cannot delete your own account", code="cannot_modify_self")
    _guard_super_admin_target(actor, user)
    await _ensure_not_last_super_admin(db, user, stays_active_super_admin=False)
    await db.delete(user)
    await db.commit()
    audit("user_deleted", actor=actor.id, user=userId, username=user.username)
    return Response(status_code=204)


@router.post("/users/{userId}/reset-password", status_code=204)
async def reset_password(
    userId: str, body: ResetPasswordIn, db: DB, actor=Depends(require_permission("users:edit"))
):
    """Admin reset: sets mustChangePassword=true and invalidates the user's existing tokens."""
    user = await _load(db, userId)
    _guard_super_admin_target(actor, user)
    user.password_hash = await hash_password(body.new_password)
    user.must_change_password = True
    user.password_changed_at = datetime.now(UTC)
    await revoke_user_sessions(db, user.id)
    await db.commit()
    audit("password_reset", actor=actor.id, user=user.id, username=user.username)
    return Response(status_code=204)


# ---- bulk provisioning ----------------------------------------------------------------------
PROVISION_STATUSES = ("active", "probation", "onboarding")
_EMAIL_OK = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@router.post("/users/provision", response_model=ProvisionOut)
async def provision_users(
    body: ProvisionIn,
    db: DB,
    response: Response,
    actor=Depends(require_permission("users:create")),
    format: str = Query("json", pattern="^(json|csv)$"),
):
    """Create a login for every employee who has none (status active / probation / onboarding).

    Username comes from the work email (numbered on collision), the account uses the work email,
    `roleId` defaults to the system "Employee" role, and a one-time password is generated and
    returned **once** (`mustChangePassword` is on, so it is replaced at first login). Employees
    without a usable or unique email are skipped with the reason. At most 200 per call: repeat the
    call for the `remaining` ones. Use `dryRun: true` to preview, `?format=csv` to download.
    """
    role = await _require_role(db, body.role_id or EMPLOYEE_ROLE_ID)
    if role.id == SUPER_ADMIN_ROLE_ID:
        raise field_error("roleId", "Super Admin accounts cannot be provisioned in bulk")

    has_account = select(User.id).where(User.employee_id == Employee.id).exists()
    stmt = (
        select(Employee)
        .where(Employee.status.in_(PROVISION_STATUSES), ~has_account)
        .order_by(Employee.employee_code, Employee.id)
    )
    if body.employee_ids is not None:
        stmt = stmt.where(Employee.id.in_(body.employee_ids))
    eligible = list((await db.execute(stmt)).scalars())
    batch, remaining = eligible[:MAX_PER_CALL], max(0, len(eligible) - MAX_PER_CALL)

    skipped: list[ProvisionSkipped] = []
    if body.employee_ids:  # say why each requested employee is not getting an account
        wanted = set(body.employee_ids) - {e.id for e in eligible}
        known = {
            e.id: e for e in (await db.execute(select(Employee).where(Employee.id.in_(wanted)))).scalars()
        }
        linked = set((await db.execute(
            select(User.employee_id).where(User.employee_id.in_(wanted)))).scalars())
        for emp_id in sorted(wanted):
            e = known.get(emp_id)
            reason = (
                "employee not found" if e is None
                else "already has an account" if emp_id in linked
                else f"status '{e.status}' is not eligible"
            )
            skipped.append(ProvisionSkipped(
                employee_id=emp_id, employee_name=e.name if e else None, reason=reason))

    taken_names = {u.lower() for u in (await db.execute(select(User.username))).scalars()}
    taken_emails = {
        u.lower() for u in (await db.execute(select(User.email).where(User.email.is_not(None)))).scalars()
    }
    plan: list[tuple[Employee, str, str]] = []
    for e in batch:
        email = (e.email or "").strip().lower()
        if not _EMAIL_OK.match(email) or len(email) > 255:
            skipped.append(ProvisionSkipped(employee_id=e.id, employee_name=e.name,
                                            reason="employee has no usable email"))
        elif email in taken_emails:
            skipped.append(ProvisionSkipped(employee_id=e.id, employee_name=e.name,
                                            reason="email already used by another account"))
        else:
            username = pick_username(email.split("@")[0], e.employee_code, taken_names)
            taken_names.add(username)
            taken_emails.add(email)
            plan.append((e, username, email))

    passwords: list[str | None] = [None] * len(plan)
    users: list[User | None] = [None] * len(plan)
    if not body.dry_run and plan:
        passwords = [generate_password() for _ in plan]
        hashes = await asyncio.gather(*(hash_password(p) for p in passwords))
        users = [
            User(username=username, name=e.name[:150], email=email, role_id=role.id, status="active",
                 employee_id=e.id, must_change_password=True, password_hash=h)
            for (e, username, email), h in zip(plan, hashes, strict=True)
        ]
        db.add_all(users)
        try:
            await db.commit()
        except IntegrityError as exc:  # someone created a conflicting account meanwhile
            await db.rollback()
            raise AppError(409, "Accounts changed while provisioning; run it again",
                           code="conflict") from exc
    created = [
        ProvisionedUser(employee_id=e.id, employee_name=e.name, user_id=u.id if u else None,
                        username=username, email=email, temporary_password=pw)
        for (e, username, email), u, pw in zip(plan, users, passwords, strict=True)
    ]
    audit("users_provisioned", actor=actor.id, created=len(created), skipped=len(skipped),
          dry_run=body.dry_run or None, role=role.id)  # never the passwords

    result = ProvisionOut(dry_run=body.dry_run, created=created, skipped=skipped, remaining=remaining)
    if format == "csv":
        rows = [[c.employee_id, c.employee_name, c.username, c.email, c.temporary_password, "created", ""]
                for c in created]
        rows += [[s.employee_id, s.employee_name, "", "", "", "skipped", s.reason] for s in skipped]
        out = csv_response(
            ["employeeId", "employeeName", "username", "email", "temporaryPassword", "result", "reason"],
            rows, "provisioned-users.csv",
        )
        out.headers["Cache-Control"] = "no-store"
        return out
    response.headers["Cache-Control"] = "no-store"  # the body holds one-time passwords
    return result
