from datetime import UTC, datetime

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, select

from app.api.deps import DB, AuthenticatedUserDep, _principal
from app.core.audit import audit, audit_warning
from app.core.errors import AppError
from app.core.security import (
    create_access_token,
    hash_password,
    login_throttle,
    verify_password,
)
from app.core.session import (
    ACCESS_COOKIE,
    REFRESH_COOKIE,
    check_refresh_request,
    clear_session_cookies,
    issue_refresh_token,
    new_csrf_token,
    revoke_presented_family,
    revoke_user_sessions,
    rotate_refresh_token,
    set_session_cookies,
)
from app.models.user import User
from app.schemas.user import ChangePasswordIn, LoginIn, TokenOut

router = APIRouter(tags=["auth"])


async def _start_session(
    db, response: Response, user: User, family_id: str | None = None, refresh_raw: str | None = None
) -> TokenOut:
    """Issue access + refresh + CSRF, set the cookies, and return the body (still carries the
    access token for non-browser clients). Caller must have the user loaded; this commits."""
    token, expires_in = create_access_token(user.id)
    csrf = new_csrf_token()
    if refresh_raw is None:
        refresh_raw = await issue_refresh_token(db, user.id, family_id)
    await db.commit()
    set_session_cookies(
        response, access_token=token, access_ttl=expires_in, refresh_token=refresh_raw, csrf_token=csrf
    )
    return TokenOut(access_token=token, expires_in=expires_in, csrf_token=csrf, user=_principal(user))


@router.post("/auth/login", response_model=TokenOut)
async def login(body: LoginIn, db: DB, response: Response):
    username = body.username.strip().lower()
    wait = login_throttle.retry_after(username)
    if wait:
        audit_warning("login_blocked", username=username, retry_after=wait)
        raise AppError(
            429,
            f"Too many failed sign-in attempts. Try again in {max(1, wait // 60 + (wait % 60 > 0))} minute(s).",
            code="too_many_attempts",
        )

    # `username` field accepts either the username or the account's email (emails are unique,
    # case-insensitively, and a username never contains "@", so the two cannot collide).
    column = User.email if "@" in username else User.username
    user = (
        await db.execute(select(User).where(func.lower(column) == username))
    ).unique().scalar_one_or_none()
    ok = await verify_password(user.password_hash if user else None, body.password)
    if user is None or not ok:
        login_throttle.failure(username)
        audit_warning("login_failure", username=username)
        raise AppError(401, "Invalid username or password", code="invalid_credentials")
    if user.status != "active":
        audit_warning("login_denied_disabled", actor=user.id, username=username)
        raise AppError(403, "This account is disabled", code="account_disabled")

    login_throttle.success(username)
    user.last_login_at = datetime.now(UTC)
    out = await _start_session(db, response, user)
    audit("login_success", actor=user.id, username=user.username)
    return out


@router.post("/auth/refresh", response_model=TokenOut)
async def refresh(request: Request, db: DB, response: Response):
    """Cookie session renewal (also restores a session after a page reload). Rotates the refresh
    token; send `X-Requested-With: XMLHttpRequest` (no CSRF token needed, so reload works)."""
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise AppError(401, "Authentication required", code="unauthorized")
    check_refresh_request(request)
    user_id, new_raw = await rotate_refresh_token(db, raw)
    user = (await db.execute(select(User).where(User.id == user_id))).unique().scalar_one_or_none()
    if user is None or user.status != "active":
        await revoke_user_sessions(db, user_id)
        await db.commit()
        clear_session_cookies(response)
        raise AppError(401, "Invalid or expired session", code="invalid_token")
    return await _start_session(db, response, user, refresh_raw=new_raw)


@router.post("/auth/change-password", response_model=TokenOut)
async def change_password(
    body: ChangePasswordIn, db: DB, me: AuthenticatedUserDep, response: Response
):
    """Authenticated (allowed while a password change is forced). Returns a fresh session:
    tokens and refresh cookies issued before the change stop working."""
    user = (
        await db.execute(select(User).where(User.id == me.id))
    ).unique().scalar_one()
    if not await verify_password(user.password_hash, body.current_password):
        audit_warning("password_change_failure", actor=user.id)
        raise AppError(
            400, "Current password is incorrect", code="invalid_current_password",
            fields={"currentPassword": "Current password is incorrect"},
        )
    if body.new_password == body.current_password:
        raise AppError(
            422, "Validation failed", code="validation_error",
            fields={"newPassword": "must differ from the current password"},
        )
    user.password_hash = await hash_password(body.new_password)
    user.must_change_password = False
    user.password_changed_at = datetime.now(UTC)
    await revoke_user_sessions(db, user.id)
    out = await _start_session(db, response, user)
    audit("password_changed", actor=user.id)
    return out


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, db: DB, me: AuthenticatedUserDep):
    """Revokes the refresh-token family and clears the session cookies. A bearer-only client
    just discards its access token (it expires within minutes)."""
    await revoke_presented_family(db, request.cookies.get(REFRESH_COOKIE))
    await db.commit()
    audit("logout", actor=me.id)
    response = Response(status_code=204)
    if request.cookies.get(ACCESS_COOKIE) or request.cookies.get(REFRESH_COOKIE):
        clear_session_cookies(response)
    return response
