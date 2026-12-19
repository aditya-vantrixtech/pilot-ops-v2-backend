from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.employee import Employee
from app.models.user import User
from app.schemas.common import Ref


def field_error(field: str, message: str) -> AppError:
    """422 `validation_error` pointing at one request field (camelCase)."""
    return AppError(422, "Validation failed", code="validation_error", fields={field: message})


async def commit_unique(db: AsyncSession, constraint: str, field: str, message: str) -> None:
    """Commit; a lost race on unique constraint `constraint` becomes the same 422 as the pre-check."""
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        if constraint in str(exc.orig):
            raise field_error(field, message) from exc
        raise


async def validate_refs(db: AsyncSession, checks: list[tuple[str, Any, Any]]) -> None:
    """checks = [(requestField, Model, id_or_ids)]. Raises one 422 listing every bad reference."""
    bad: dict[str, str] = {}
    for field, model, value in checks:
        if value is None:
            continue
        ids = set(value) if isinstance(value, (list, set, tuple)) else {value}
        if not ids:
            continue
        found = set((await db.execute(select(model.id).where(model.id.in_(ids)))).scalars())
        missing = sorted(ids - found)
        if missing:
            bad[field] = f"{model.__name__} not found: {', '.join(missing)}"
    if bad:
        raise AppError(422, "Validation failed", code="validation_error", fields=bad)


async def actor_refs(db: AsyncSession, ids: set[str]) -> dict[str, Ref]:
    """Resolve ids of acting users (uploaders, comment authors...) to Refs.

    Acting ids are user ids (`usr_...`) or employee ids; there is no hard FK, so rows keep
    their history if the user/employee is later deleted (the id is then shown as the name).
    """
    ids = {i for i in ids if i}
    refs: dict[str, Ref] = {}
    if ids:
        rows = (await db.execute(select(Employee).where(Employee.id.in_(ids)))).scalars()
        refs = {e.id: Ref(id=e.id, name=e.name) for e in rows}
        rest = ids - refs.keys()
        if rest:
            users = (await db.execute(select(User.id, User.name).where(User.id.in_(rest)))).all()
            refs.update({uid: Ref(id=uid, name=name) for uid, name in users})
    for i in ids - refs.keys():
        refs[i] = Ref(id=i, name=i)
    return refs


async def get_or_404(db: AsyncSession, model: Any, id_: str, options: list | None = None,
                     label: str | None = None, populate: bool = False) -> Any:
    stmt = select(model).where(model.id == id_).options(*(options or []))
    if populate:
        stmt = stmt.execution_options(populate_existing=True)
    obj = (await db.execute(stmt)).unique().scalar_one_or_none()
    if obj is None:
        from app.core.errors import not_found

        raise not_found(label or model.__name__)
    return obj


def apply_patch(obj: Any, patch: dict[str, Any]) -> None:
    """Set attributes from a PATCH dict; reject nulls on NOT NULL columns with a 422."""
    from pydantic.alias_generators import to_camel

    cols = obj.__table__.c
    bad = {
        to_camel(k): "cannot be null"
        for k, v in patch.items()
        if v is None and k in cols and not cols[k].nullable
    }
    if bad:
        raise AppError(422, "Validation failed", code="validation_error", fields=bad)
    for k, v in patch.items():
        setattr(obj, k, v)
