"""Idempotent seed of the Super Admin role and the initial `superadmin` user."""

import logging

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.permissions import ALL_PERMISSIONS, SUPER_ADMIN_ROLE_ID, SUPER_ADMIN_ROLE_NAME
from app.core.security import hash_password
from app.models.user import Role, User

log = logging.getLogger("app.seed")
SUPERADMIN_USERNAME = "superadmin"
SUPERADMIN_ID = "usr_superadmin"
DEFAULT_INITIAL_PASSWORD = "admin123"


def check_initial_password_allowed() -> None:
    s = get_settings()
    if not s.is_development and s.superadmin_initial_password == DEFAULT_INITIAL_PASSWORD:
        raise RuntimeError(
            "Refusing to seed the superadmin with the default password outside ENV=development: "
            "set SUPERADMIN_INITIAL_PASSWORD."
        )


async def seed_auth(db: AsyncSession) -> None:
    """Create what is missing; never modify an existing user (so passwords survive restarts)."""
    role = await db.get(Role, SUPER_ADMIN_ROLE_ID)
    if role is None:
        db.add(
            Role(
                id=SUPER_ADMIN_ROLE_ID,
                name=SUPER_ADMIN_ROLE_NAME,
                description="Full access to everything, including future permissions",
                permissions=list(ALL_PERMISSIONS),
                is_system=True,
            )
        )
    else:  # keep the stored snapshot current; resolution is always dynamic anyway
        role.is_system = True
        role.permissions = list(ALL_PERMISSIONS)
    try:
        await db.flush()
    except IntegrityError:  # another worker seeded concurrently
        await db.rollback()

    exists = (
        await db.execute(select(User.id).where(func.lower(User.username) == SUPERADMIN_USERNAME))
    ).first()
    if exists is None:
        check_initial_password_allowed()
        db.add(
            User(
                id=SUPERADMIN_ID,
                username=SUPERADMIN_USERNAME,
                name="Super Admin",
                role_id=SUPER_ADMIN_ROLE_ID,
                status="active",
                must_change_password=True,
                password_hash=await hash_password(get_settings().superadmin_initial_password),
            )
        )
        log.info("Seeded user %r", SUPERADMIN_USERNAME)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()


async def warn_if_default_credentials(db: AsyncSession) -> None:
    if get_settings().is_development:
        return
    pending = (
        await db.execute(
            select(User.id).where(
                func.lower(User.username) == SUPERADMIN_USERNAME, User.must_change_password.is_(True)
            )
        )
    ).first()
    if pending:
        log.warning(
            "SECURITY: user %r still has mustChangePassword=true (initial password never changed) "
            "while ENV=%s",
            SUPERADMIN_USERNAME,
            get_settings().env,
        )
