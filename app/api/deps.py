from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic.alias_generators import to_snake
from sqlalchemy import Select, String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.errors import AppError
from app.core.permissions import ALL_PERMISSION_SET, METHOD_ACTION
from app.core.security import decode_access_token
from app.core.session import ACCESS_COOKIE, check_csrf
from app.models.user import User
from app.schemas.common import CurrentUser, Page, PageMeta

DB = Annotated[AsyncSession, Depends(get_db)]


_bearer = HTTPBearer(auto_error=False)


def _principal(user: User) -> CurrentUser:
    return CurrentUser(
        id=user.id,
        username=user.username,
        name=user.name,
        role=user.role.name,
        permissions=[p for p in user.role.effective_permissions if p in ALL_PERMISSION_SET],
        must_change_password=user.must_change_password,
        role_id=user.role_id,
        employee_id=user.employee_id,
    )


async def get_authenticated_user(
    request: Request, db: DB, creds: HTTPAuthorizationCredentials | None = Depends(_bearer)
) -> CurrentUser:
    """Bearer header (preferred) or access cookie -> active user. Cookie auth on unsafe methods
    also needs the CSRF header. Does NOT apply the forced-password-change gate."""
    if creds is not None:
        token = creds.credentials
    else:
        token = request.cookies.get(ACCESS_COOKIE)
        if not token:
            raise AppError(401, "Authentication required", code="unauthorized")
        check_csrf(request)
    claims = decode_access_token(token)
    if claims is None:
        raise AppError(401, "Invalid or expired token", code="invalid_token")
    user = (
        await db.execute(select(User).where(User.id == str(claims["sub"])))
    ).unique().scalar_one_or_none()
    if user is None:
        raise AppError(401, "Invalid or expired token", code="invalid_token")
    changed = user.password_changed_at
    if changed is not None and int(claims.get("iat", 0)) < int(changed.timestamp()):
        raise AppError(401, "Session expired, please sign in again", code="invalid_token")
    if user.status != "active":
        raise AppError(403, "This account is disabled", code="account_disabled")
    return _principal(user)


AuthenticatedUserDep = Annotated[CurrentUser, Depends(get_authenticated_user)]


async def get_current_user(user: AuthenticatedUserDep) -> CurrentUser:
    """Auth seam used by every router: valid token AND password already changed."""
    if user.must_change_password:
        raise AppError(
            403, "You must change your password before continuing", code="password_change_required"
        )
    return user


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


async def require_employee(user: CurrentUserDep) -> CurrentUser:
    """Self-service guard: the caller's account must be linked to an employee record."""
    if user.employee_id is None:
        raise AppError(403, "Your account is not linked to an employee", code="forbidden")
    return user


SelfDep = Annotated[CurrentUser, Depends(require_employee)]


def _forbidden(missing: str) -> AppError:
    return AppError(403, f"Missing permission: {missing}", code="forbidden")


def require_permission(key: str):
    """Dependency factory: `dependencies=[Depends(require_permission("users:view"))]`."""

    async def dep(user: CurrentUserDep) -> CurrentUser:
        if key not in user.permissions:
            raise _forbidden(key)
        return user

    return dep


def require_any(*keys: str):
    """Dependency factory: holding any one of the given permissions is enough."""

    async def dep(user: CurrentUserDep) -> CurrentUser:
        if not any(k in user.permissions for k in keys):
            raise _forbidden(" or ".join(keys))
        return user

    return dep


def require_module(*modules: str):
    """Router-level guard: HTTP method -> action (GET view, POST create, PUT/PATCH edit, DELETE delete).

    With several modules, holding the permission for any one of them is enough.
    """

    async def dep(request: Request, user: CurrentUserDep) -> CurrentUser:
        action = METHOD_ACTION.get(request.method, "view")
        needed = [f"{m}:{action}" for m in modules]
        if not any(n in user.permissions for n in needed):
            raise _forbidden(" or ".join(needed))
        return user

    return dep


@dataclass
class ListParams:
    page: int = Query(1, ge=1)
    page_size: int = Query(20, ge=1, le=200, alias="pageSize")
    sort: str = Query("-createdAt")
    search: str | None = Query(None)


ListQuery = Annotated[ListParams, Depends()]


async def paginate(
    db: AsyncSession,
    stmt: Select,
    model: Any,
    params: ListParams,
    search_cols: list[Any] | None = None,
    sort_fields: set[str] | None = None,
) -> tuple[list[Any], PageMeta]:
    """Apply search + sort + pagination to a select over `model` and return (rows, meta)."""
    if params.search and search_cols:
        term = f"%{params.search.strip()}%"
        stmt = stmt.where(or_(*[c.ilike(term) for c in search_cols]))

    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar_one()

    for key in [k.strip() for k in params.sort.split(",") if k.strip()]:
        desc = key.startswith("-")
        name = key.lstrip("-+")
        if sort_fields is not None and name not in sort_fields:
            continue
        col = getattr(model, to_snake(name), None)
        if col is not None:
            if isinstance(getattr(col, "type", None), String):
                col = func.lower(col)  # case-insensitive text sort regardless of DB collation
            stmt = stmt.order_by(col.desc() if desc else col.asc())
    stmt = stmt.order_by(model.id)  # stable tiebreaker

    stmt = stmt.limit(params.page_size).offset((params.page - 1) * params.page_size)
    rows = (await db.execute(stmt)).scalars().unique().all()
    return list(rows), PageMeta(page=params.page, page_size=params.page_size, total=total)


def page_of(data: list[Any], meta: PageMeta) -> Page:
    return Page(data=data, meta=meta)
