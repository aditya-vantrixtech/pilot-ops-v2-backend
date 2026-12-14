import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.session import CSRF_HEADER, REFRESH_COOKIE
from app.models.user import RefreshToken, User

from .conftest import _http

XHR = {"X-Requested-With": "XMLHttpRequest"}
CREDS = {"username": "superadmin", "password": "admin123"}


async def _cookie_login(anon):
    r = await anon.post("/auth/login", json=CREDS)
    assert r.status_code == 200, r.text
    return r.json()


async def _force_change_off(engine):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        u = (await db.execute(select(User).where(User.username == "superadmin"))).unique().scalar_one()
        u.must_change_password = False
        await db.commit()


@pytest.mark.asyncio
async def test_login_sets_httponly_cookies(anon):
    r = await anon.post("/auth/login", json=CREDS)
    assert r.status_code == 200
    raw = r.headers.get_list("set-cookie")
    by_name = {c.split("=", 1)[0]: c.lower() for c in raw}
    assert "httponly" in by_name["access_token"]
    assert "httponly" in by_name["refresh_token"]
    assert "path=/api/v1/auth" in by_name["refresh_token"]
    assert "httponly" not in by_name["csrf_token"]
    assert all("samesite=lax" in c for c in by_name.values())
    assert r.json()["csrfToken"]


@pytest.mark.asyncio
async def test_cookie_auth_reads_and_csrf_guards_writes(engine, anon):
    await _force_change_off(engine)
    body = await _cookie_login(anon)
    # GET works with the cookie alone
    assert (await anon.get("/departments")).status_code == 200
    # unsafe request without the header is rejected
    r = await anon.post("/departments", json={"name": "Ops"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    # wrong token rejected, right token accepted
    r = await anon.post("/departments", json={"name": "Ops"}, headers={CSRF_HEADER: "nope"})
    assert r.status_code == 403
    r = await anon.post("/departments", json={"name": "Ops"}, headers={CSRF_HEADER: body["csrfToken"]})
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_bearer_requests_skip_csrf(engine, anon):
    await _force_change_off(engine)
    body = await _cookie_login(anon)
    anon.cookies.clear()
    r = await anon.post(
        "/departments", json={"name": "Ops"}, headers={"Authorization": f"Bearer {body['accessToken']}"}
    )
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_refresh_rotates_and_old_token_is_dead(engine, anon):
    await _cookie_login(anon)
    old = anon.cookies.get(REFRESH_COOKIE, path="/api/v1/auth")
    r = await anon.post("/auth/refresh", headers=XHR)
    assert r.status_code == 200, r.text
    new = anon.cookies.get(REFRESH_COOKIE, path="/api/v1/auth")
    assert new and new != old
    assert r.json()["user"]["username"] == "superadmin"
    # replaying the rotated token (outside the grace window) kills the whole family
    from app.core import session

    session.REUSE_GRACE_SECONDS = -1
    try:
        async with _http(engine) as other:
            other.cookies.set(REFRESH_COOKIE, old, path="/api/v1/auth")
            r = await other.post("/auth/refresh", headers=XHR)
            assert r.status_code == 401
    finally:
        session.REUSE_GRACE_SECONDS = 10
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        rows = (await db.execute(select(RefreshToken))).scalars().all()
        assert rows and all(t.revoked_at is not None for t in rows)


@pytest.mark.asyncio
async def test_refresh_needs_cookie_custom_header_and_allowed_origin(anon):
    assert (await anon.post("/auth/refresh", headers=XHR)).status_code == 401  # no cookie
    await _cookie_login(anon)
    r = await anon.post("/auth/refresh")  # cookie but no custom header
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r = await anon.post("/auth/refresh", headers={**XHR, "Origin": "https://evil.example"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r = await anon.post("/auth/refresh", headers={**XHR, "Origin": "http://localhost:3000"})
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_refresh_restores_session_without_csrf_token(engine, anon):
    """Page reload: new browser memory, only cookies; refresh must work and hand back a csrfToken."""
    await _force_change_off(engine)
    await _cookie_login(anon)
    anon.cookies.delete("csrf_token")
    anon.cookies.delete("access_token")
    r = await anon.post("/auth/refresh", headers=XHR)
    assert r.status_code == 200, r.text
    assert (await anon.post("/departments", json={"name": "Ops"}, headers={CSRF_HEADER: r.json()["csrfToken"]})).status_code == 201


@pytest.mark.asyncio
async def test_logout_revokes_refresh_and_clears_cookies(engine, anon):
    await _force_change_off(engine)
    body = await _cookie_login(anon)
    saved = anon.cookies.get(REFRESH_COOKIE, path="/api/v1/auth")
    r = await anon.post("/auth/logout", headers={CSRF_HEADER: body["csrfToken"]})
    assert r.status_code == 204
    assert any("max-age=0" in c.lower() for c in r.headers.get_list("set-cookie"))
    async with _http(engine) as other:
        other.cookies.set(REFRESH_COOKIE, saved, path="/api/v1/auth")
        assert (await other.post("/auth/refresh", headers=XHR)).status_code == 401


@pytest.mark.asyncio
async def test_password_change_revokes_other_sessions(engine, anon):
    body = await _cookie_login(anon)
    async with _http(engine) as other:
        await other.post("/auth/login", json=CREDS)
        r = await anon.post(
            "/auth/change-password",
            json={"currentPassword": "admin123", "newPassword": "BrandNew#123"},
            headers={CSRF_HEADER: body["csrfToken"]},
        )
        assert r.status_code == 200, r.text
        assert (await other.post("/auth/refresh", headers=XHR)).status_code == 401
    # the session that changed the password got a fresh one
    assert (await anon.post("/auth/refresh", headers=XHR)).status_code == 200


@pytest.mark.asyncio
async def test_cors_preflight_allows_session_headers(anon):
    """Browsers preflight the refresh call (custom header) and cookie writes (CSRF header)."""
    for path, hdrs in (
        ("/auth/refresh", "x-requested-with"),
        ("/departments", "x-csrf-token,content-type"),
    ):
        r = await anon.options(
            path,
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": hdrs,
            },
        )
        assert r.status_code == 200, (path, r.text)
        assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
        assert r.headers["access-control-allow-credentials"] == "true"
