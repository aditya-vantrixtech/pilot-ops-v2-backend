from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic.alias_generators import to_snake
from sqlalchemy import Select, String, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.db import get_db
from app.schemas.common import CurrentUser, Page, PageMeta

DB = Annotated[AsyncSession, Depends(get_db)]


async def get_current_user() -> CurrentUser:
    """Auth seam. Returns a fixed user now; swap for JWT validation later.

    Every router depends on this, so adding real auth only changes this function.
    """
    s = get_settings()
    return CurrentUser(id=s.stub_user_id, name=s.stub_user_name, role=s.stub_user_role)


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]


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
) -> tuple[list[Any], PageMeta]:
    """Apply search + sort + pagination to a select over `model` and return (rows, meta)."""
    if params.search and search_cols:
        term = f"%{params.search.strip()}%"
        stmt = stmt.where(or_(*[c.ilike(term) for c in search_cols]))

    total = (await db.execute(select(func.count()).select_from(stmt.order_by(None).subquery()))).scalar_one()

    for key in [k.strip() for k in params.sort.split(",") if k.strip()]:
        desc = key.startswith("-")
        col = getattr(model, to_snake(key.lstrip("-+")), None)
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
