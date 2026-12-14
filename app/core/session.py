"""Cookie-based session: HttpOnly access + refresh cookies, rotating server-side refresh tokens,
and double-submit CSRF protection.

Cookies
- `access_token`  HttpOnly, path /            short-lived JWT
- `refresh_token` HttpOnly, path /api/v1/auth opaque, rotated on every use, stored hashed
- `csrf_token`    readable by JS, path /      must be echoed in `X-CSRF-Token` on unsafe methods
                                              when the request authenticates via cookie
`/auth/refresh` is the exception: it uses `check_refresh_request` (custom header + Origin) so a
page reload can restore the session before any CSRF token is known.
Bearer-header requests are not CSRF-prone and skip the check.
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.ids import new_id
from app.models.user import RefreshToken

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"
REFRESH_GUARD_HEADER = "X-Requested-With"  # fixed custom header: forces a CORS preflight cross-origin
REFRESH_COOKIE_PATH = "/api/v1/auth"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# A token rotated this recently is treated as a benign concurrent refresh (two tabs), not theft.
REUSE_GRACE_SECONDS = 10


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def _cookie_kwargs() -> dict:
    s = get_settings()
    return {
        "secure": s.cookies_secure,
        "samesite": s.cookie_samesite.lower(),
        "domain": s.cookie_domain or None,
    }


def set_session_cookies(
    response: Response, *, access_token: str, access_ttl: int, refresh_token: str, csrf_token: str
) -> None:
    s = get_settings()
    kw = _cookie_kwargs()
    refresh_ttl = s.refresh_token_days * 86400
    response.set_cookie(ACCESS_COOKIE, access_token, max_age=access_ttl, path="/", httponly=True, **kw)
    response.set_cookie(
        REFRESH_COOKIE, refresh_token, max_age=refresh_ttl, path=REFRESH_COOKIE_PATH, httponly=True, **kw
    )
    response.set_cookie(CSRF_COOKIE, csrf_token, max_age=refresh_ttl, path="/", httponly=False, **kw)


def clear_session_cookies(response: Response) -> None:
    kw = _cookie_kwargs()
    response.delete_cookie(ACCESS_COOKIE, path="/", httponly=True, **kw)
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH, httponly=True, **kw)
    response.delete_cookie(CSRF_COOKIE, path="/", httponly=False, **kw)


def check_csrf(request: Request) -> None:
    """Double-submit check for cookie-authenticated unsafe requests."""
    if request.method in SAFE_METHODS:
        return
    cookie = request.cookies.get(CSRF_COOKIE)
    header = request.headers.get(CSRF_HEADER)
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise AppError(403, "CSRF token missing or invalid", code="csrf_failed")


def check_refresh_request(request: Request) -> None:
    """CSRF guard for /auth/refresh, which must work with no CSRF token in memory (page reload).

    Requires a custom header (cross-origin senders need a CORS preflight, which fails for origins
    outside CORS_ORIGINS) and, when the browser sends one, an allowed Origin (covers sibling
    subdomains, which SameSite does not).
    """
    origin = request.headers.get("origin")
    if origin is not None and origin not in get_settings().cors_origins:
        raise AppError(403, "Origin not allowed", code="csrf_failed")
    if request.headers.get(REFRESH_GUARD_HEADER) != "XMLHttpRequest":
        raise AppError(403, f"{REFRESH_GUARD_HEADER}: XMLHttpRequest header required", code="csrf_failed")


# ---- refresh tokens -----------------------------------------------------------------
async def issue_refresh_token(db: AsyncSession, user_id: str, family_id: str | None = None) -> str:
    """Create and persist a refresh token (caller commits). Returns the raw token."""
    raw = secrets.token_urlsafe(48)
    db.add(
        RefreshToken(
            user_id=user_id,
            family_id=family_id or new_id("rtf"),
            token_hash=_hash(raw),
            expires_at=datetime.now(UTC) + timedelta(days=get_settings().refresh_token_days),
        )
    )
    return raw


async def rotate_refresh_token(db: AsyncSession, raw: str) -> tuple[str, str]:
    """Validate + rotate. Returns (user_id, new_raw_token); caller commits.

    Presenting an already-rotated token outside the grace window revokes its whole family.
    """
    invalid = AppError(401, "Invalid or expired session", code="invalid_token")
    row = (
        await db.execute(select(RefreshToken).where(RefreshToken.token_hash == _hash(raw)))
    ).scalar_one_or_none()
    if row is None:
        raise invalid
    now = datetime.now(UTC)
    if row.revoked_at is not None:
        if (now - row.revoked_at).total_seconds() > REUSE_GRACE_SECONDS:
            await revoke_family(db, row.family_id)
            await db.commit()  # persist the revocation even though we raise
        raise invalid
    if row.expires_at <= now:
        raise invalid
    # Atomic claim: only one concurrent request wins the rotation.
    claimed = await db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == row.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if claimed.rowcount != 1:
        raise invalid
    return row.user_id, await issue_refresh_token(db, row.user_id, row.family_id)


async def revoke_family(db: AsyncSession, family_id: str) -> None:
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


async def revoke_user_sessions(db: AsyncSession, user_id: str) -> None:
    """Revoke every live refresh token of a user (caller commits)."""
    await db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )


async def revoke_presented_family(db: AsyncSession, raw: str | None) -> None:
    if not raw:
        return
    row = (
        await db.execute(select(RefreshToken).where(RefreshToken.token_hash == _hash(raw)))
    ).scalar_one_or_none()
    if row is not None:
        await revoke_family(db, row.family_id)
