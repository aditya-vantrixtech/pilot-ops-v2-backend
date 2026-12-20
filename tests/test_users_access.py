import asyncio
import logging

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.permissions import ALL_PERMISSIONS, CATALOG, SUPER_ADMIN_ROLE_ID
from app.models.user import Role, User
from app.services.seed import seed_auth, warn_if_default_credentials

PW = "Passw0rd!x"


# ---- helpers ---------------------------------------------------------------------
async def mk_role(client, name="Viewer", permissions=("employees:view",), **kw):
    r = await client.post("/roles", json={"name": name, "permissions": list(permissions), **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def mk_user(client, role_id, username="jdoe", **kw):
    body = {"username": username, "name": "Jane Doe", "roleId": role_id, "password": PW,
            "mustChangePassword": False, **kw}
    r = await client.post("/users", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def as_user(login, client, permissions, username="actor"):
    """Create a role with `permissions` + a user; return (that user's auth headers, user)."""
    role = await mk_role(client, f"R-{username}", permissions)
    user = await mk_user(client, role["id"], username)
    return await login(username, PW), user


def err(r):
    return r.json()["error"]


# ---- seed ------------------------------------------------------------------------
async def test_seed_creates_super_admin_and_is_idempotent(engine):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        before = (await db.execute(select(User))).unique().scalar_one()
        assert before.username == "superadmin" and before.must_change_password is True
        assert before.role_id == SUPER_ADMIN_ROLE_ID and before.status == "active"
        old_hash = before.password_hash
        before.password_hash = "custom-hash-set-by-admin"
        await db.commit()
    for _ in range(2):
        async with maker() as db:
            await seed_auth(db)
    async with maker() as db:
        assert (await db.execute(select(func.count()).select_from(User))).scalar_one() == 1
        # Super Admin + the seeded system "Employee" role, never duplicated by re-seeding
        assert (await db.execute(select(func.count()).select_from(Role))).scalar_one() == 2
        u = (await db.execute(select(User))).unique().scalar_one()
        assert u.password_hash == "custom-hash-set-by-admin" != old_hash  # never overwritten
        role = await db.get(Role, SUPER_ADMIN_ROLE_ID)
        assert role.is_system and role.name == "Super Admin"


async def test_seed_does_not_touch_existing_user(engine):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        u = (await db.execute(select(User))).unique().scalar_one()
        u.must_change_password = False
        u.name = "Renamed"
        await db.commit()
    async with maker() as db:
        await seed_auth(db)
        u = (await db.execute(select(User))).unique().scalar_one()
        assert u.must_change_password is False and u.name == "Renamed"


async def test_startup_warning_when_superadmin_unchanged_outside_dev(engine, monkeypatch, caplog):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    s = get_settings()
    monkeypatch.setattr(s, "env", "production")
    with caplog.at_level(logging.WARNING, logger="app.seed"):
        async with maker() as db:
            await warn_if_default_credentials(db)
    assert any("mustChangePassword" in r.message for r in caplog.records)
    caplog.clear()
    monkeypatch.setattr(s, "env", "development")
    async with maker() as db:
        await warn_if_default_credentials(db)
    assert not caplog.records


async def test_seed_refuses_default_password_outside_dev(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        await db.execute(User.__table__.delete())
        await db.commit()
    monkeypatch.setattr(get_settings(), "env", "production")
    async with maker() as db:
        with pytest.raises(RuntimeError):
            await seed_auth(db)


# ---- auth ------------------------------------------------------------------------
async def test_login_success_shape_and_last_login(anon, client):
    r = await anon.post("/auth/login", json={"username": "SuperAdmin", "password": "admin123"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"accessToken", "tokenType", "expiresIn", "csrfToken", "user"}
    assert b["tokenType"] == "bearer" and b["expiresIn"] == 900
    assert set(b["user"]) == {"id", "username", "name", "role", "permissions", "mustChangePassword",
                              "employeeId"}
    assert b["user"]["role"] == "Super Admin" and b["user"]["permissions"] == ALL_PERMISSIONS
    assert "passwordHash" not in r.text and "password_hash" not in r.text
    users = (await client.get("/users")).json()["data"]
    assert users[0]["lastLoginAt"] is not None


async def test_login_with_email(anon, client):
    role = await mk_role(client)
    u = await mk_user(client, role["id"], email="Jane.Doe@Example.com")
    for ident in (u["email"], u["email"].upper()):  # emails are case-insensitive
        r = await anon.post("/auth/login", json={"username": ident, "password": PW})
        assert r.status_code == 200, r.text
        assert r.json()["user"]["id"] == u["id"]
    r = await anon.post("/auth/login", json={"username": u["email"], "password": "wrong"})
    assert r.status_code == 401 and err(r)["code"] == "invalid_credentials"
    r = await anon.post("/auth/login", json={"username": "nobody@example.com", "password": PW})
    assert r.status_code == 401


async def test_login_failures_are_generic(anon):
    wrong = await anon.post("/auth/login", json={"username": "superadmin", "password": "nope"})
    unknown = await anon.post("/auth/login", json={"username": "ghost", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert err(wrong) == err(unknown)
    assert err(wrong)["code"] == "invalid_credentials"


async def test_login_disabled_user(anon, client):
    role = await mk_role(client)
    u = await mk_user(client, role["id"])
    assert (await client.patch(f"/users/{u['id']}", json={"status": "disabled"})).status_code == 200
    r = await anon.post("/auth/login", json={"username": "jdoe", "password": PW})
    assert r.status_code == 403 and err(r)["code"] == "account_disabled"
    # wrong password on a disabled account does not reveal its status
    r = await anon.post("/auth/login", json={"username": "jdoe", "password": "wrong"})
    assert r.status_code == 401 and err(r)["code"] == "invalid_credentials"


async def test_disabled_user_token_stops_working(client, login):
    headers, user = await as_user(login, client, ["employees:view"])
    assert (await client.get("/employees", headers=headers)).status_code == 200
    await client.patch(f"/users/{user['id']}", json={"status": "disabled"})
    r = await client.get("/employees", headers=headers)
    assert r.status_code in (401, 403)
    assert (await client.get("/me", headers=headers)).status_code in (401, 403)


async def test_login_lockout_after_repeated_failures(anon, monkeypatch):
    monkeypatch.setattr(get_settings(), "login_max_failures", 3)
    for _ in range(3):
        r = await anon.post("/auth/login", json={"username": "superadmin", "password": "bad"})
        assert r.status_code == 401
    # even the right password is refused while locked
    r = await anon.post("/auth/login", json={"username": "superadmin", "password": "admin123"})
    assert r.status_code == 429 and err(r)["code"] == "too_many_attempts"
    # unknown usernames are throttled identically (no user enumeration)
    for _ in range(3):
        await anon.post("/auth/login", json={"username": "ghost", "password": "bad"})
    r = await anon.post("/auth/login", json={"username": "ghost", "password": "bad"})
    assert r.status_code == 429


async def test_successful_login_resets_failure_count(anon, monkeypatch):
    monkeypatch.setattr(get_settings(), "login_max_failures", 3)
    for _ in range(2):
        await anon.post("/auth/login", json={"username": "superadmin", "password": "bad"})
    ok = await anon.post("/auth/login", json={"username": "superadmin", "password": "admin123"})
    assert ok.status_code == 200
    for _ in range(2):
        await anon.post("/auth/login", json={"username": "superadmin", "password": "bad"})
    ok = await anon.post("/auth/login", json={"username": "superadmin", "password": "admin123"})
    assert ok.status_code == 200


async def test_requires_token(anon):
    r = await anon.get("/employees")
    assert r.status_code == 401 and err(r)["code"] == "unauthorized"
    r = await anon.get("/employees", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 401 and err(r)["code"] == "invalid_token"
    assert (await anon.get("/me")).status_code == 401
    assert (await anon.get("/users")).status_code == 401
    assert (await anon.get("/permissions")).status_code == 401


async def test_expired_token_rejected(anon, monkeypatch):
    monkeypatch.setattr(get_settings(), "jwt_expire_minutes", -1)
    r = await anon.post("/auth/login", json={"username": "superadmin", "password": "admin123"})
    tok = r.json()["accessToken"]
    r = await anon.get("/me", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 401


async def test_forced_password_change_gating(anon):
    r = await anon.post("/auth/login", json={"username": "superadmin", "password": "admin123"})
    h = {"Authorization": f"Bearer {r.json()['accessToken']}"}
    assert r.json()["user"]["mustChangePassword"] is True
    for method, path in [("get", "/employees"), ("get", "/users"), ("get", "/roles"),
                         ("get", "/permissions"), ("get", "/dashboard/summary"),
                         ("post", "/departments")]:
        resp = await getattr(anon, method)(path, headers=h)
        assert resp.status_code == 403, path
        assert err(resp)["code"] == "password_change_required", path
    me = await anon.get("/me", headers=h)
    assert me.status_code == 200 and me.json()["mustChangePassword"] is True
    assert (await anon.post("/auth/logout", headers=h)).status_code == 204

    r = await anon.post("/auth/change-password", headers=h,
                        json={"currentPassword": "admin123", "newPassword": "BrandNew#123"})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["mustChangePassword"] is False
    h2 = {"Authorization": f"Bearer {r.json()['accessToken']}"}
    assert (await anon.get("/employees", headers=h2)).status_code == 200
    # old password no longer works, new one does
    old = await anon.post("/auth/login", json={"username": "superadmin", "password": "admin123"})
    assert old.status_code == 401
    new = await anon.post("/auth/login", json={"username": "superadmin", "password": "BrandNew#123"})
    assert new.status_code == 200


async def test_change_password_validation(client, anon):
    r = await client.post("/auth/change-password",
                          json={"currentPassword": "wrong", "newPassword": "longenough1"})
    assert r.status_code == 400 and err(r)["code"] == "invalid_current_password"
    r = await client.post("/auth/change-password",
                          json={"currentPassword": "admin123", "newPassword": "short"})
    assert r.status_code == 422 and "newPassword" in err(r)["fields"]
    r = await client.post("/auth/change-password",
                          json={"currentPassword": "admin123", "newPassword": "admin123"})
    assert r.status_code == 422 and "newPassword" in err(r)["fields"]
    r = await anon.post("/auth/change-password", json={"currentPassword": "a", "newPassword": "bbbbbbbb"})
    assert r.status_code == 401


async def test_change_password_invalidates_old_tokens(client, anon):
    old = client.headers["Authorization"]
    await asyncio.sleep(1.1)  # token iat has 1s resolution
    r = await client.post("/auth/change-password",
                          json={"currentPassword": "admin123", "newPassword": "Another#pass1"})
    assert r.status_code == 200
    assert (await anon.get("/me", headers={"Authorization": old})).status_code == 401
    fresh = {"Authorization": f"Bearer {r.json()['accessToken']}"}
    assert (await anon.get("/me", headers=fresh)).status_code == 200


async def test_me_shape(client, login):
    me = (await client.get("/me")).json()
    assert me["role"] == "Super Admin" and me["permissions"] == ALL_PERMISSIONS
    headers, _ = await as_user(login, client, ["users:view", "employees:view"])
    me = (await client.get("/me", headers=headers)).json()
    assert me["permissions"] == ["employees:view", "users:view"] or set(me["permissions"]) == {
        "employees:view", "users:view"}
    assert me["username"] == "actor" and me["mustChangePassword"] is False and me["role"] == "R-actor"


# ---- permissions catalog ------------------------------------------------------------
async def test_permission_catalog(client):
    r = await client.get("/permissions")
    assert r.status_code == 200
    groups = r.json()
    assert [g["module"] for g in groups] == list(CATALOG)
    emp = next(g for g in groups if g["module"] == "employees")
    assert [p["action"] for p in emp["permissions"]] == ["view", "create", "edit", "delete", "export"]
    assert emp["permissions"][0] == {"key": "employees:view", "action": "view"}
    hd = next(g for g in groups if g["module"] == "helpdesk")
    assert [p["action"] for p in hd["permissions"]] == ["view", "create", "edit", "delete"]
    assert sum(len(g["permissions"]) for g in groups) == len(ALL_PERMISSIONS)


# ---- permission enforcement ----------------------------------------------------------
async def test_permission_enforcement_on_existing_routes(client, login, make):
    dep = await make.department("Ops")
    headers, _ = await as_user(login, client, ["organization:view", "employees:view"])
    assert (await client.get("/departments", headers=headers)).status_code == 200
    assert (await client.get("/employees", headers=headers)).status_code == 200
    for method, path, body in [
        ("post", "/departments", {"name": "X"}),
        ("patch", f"/departments/{dep['id']}", {"name": "Y"}),
        ("delete", f"/departments/{dep['id']}", None),
        ("get", "/assets", None),
        ("get", "/tickets", None),
        ("get", "/jobs", None),
        ("get", "/candidates", None),
        ("get", "/dashboard/summary", None),
        ("get", "/employees/export", None),
        ("post", "/employees", {}),
    ]:
        kw = {"json": body} if body is not None else {}
        r = await client.request(method, path, headers=headers, **kw)
        assert r.status_code == 403, (method, path, r.text)
        assert err(r)["code"] == "forbidden"


async def test_method_to_action_mapping(client, login):
    headers, _ = await as_user(
        login, client, ["organization:view", "organization:create", "organization:edit"]
    )
    r = await client.post("/departments", headers=headers, json={"name": "Finance"})
    assert r.status_code == 201
    dep = r.json()
    r = await client.patch(f"/departments/{dep['id']}", headers=headers, json={"name": "Fin"})
    assert r.status_code == 200
    assert (await client.delete(f"/departments/{dep['id']}", headers=headers)).status_code == 403
    assert (await client.delete(f"/departments/{dep['id']}")).status_code == 204


async def test_export_needs_export_permission(client, login):
    h1, _ = await as_user(login, client, ["employees:view"], "viewer")
    assert (await client.get("/employees/export", headers=h1)).status_code == 403
    h2, _ = await as_user(login, client, ["employees:export"], "exporter")
    assert (await client.get("/employees/export", headers=h2)).status_code == 200


async def test_permission_change_takes_effect_immediately(client, login):
    headers, user = await as_user(login, client, ["employees:view"])
    assert (await client.get("/departments", headers=headers)).status_code == 403
    r = await client.patch(f"/roles/{user['roleId']}",
                           json={"permissions": ["employees:view", "organization:view"]})
    assert r.status_code == 200
    assert (await client.get("/departments", headers=headers)).status_code == 200


async def test_users_and_roles_endpoints_require_their_permissions(client, login):
    h, _ = await as_user(login, client, ["employees:view"])
    for path in ("/users", "/roles", "/permissions"):
        assert (await client.get(path, headers=h)).status_code == 403
    assert (await client.post("/users", headers=h, json={})).status_code == 403
    assert (await client.post("/roles", headers=h, json={})).status_code == 403
    assert (await client.delete("/roles/role_x", headers=h)).status_code == 403
    assert (await client.delete("/users/usr_x", headers=h)).status_code == 403
    assert (await client.post("/users/usr_x/reset-password", headers=h, json={})).status_code == 403


# ---- roles ------------------------------------------------------------------------------
async def test_role_crud(client):
    role = await mk_role(client, "HR Manager", ["employees:view", "employees:edit", "employees:view"],
                         description="People ops")
    assert set(role) == {"id", "name", "description", "permissions", "isSystem", "userCount",
                         "createdAt", "updatedAt"}
    assert role["permissions"] == ["employees:view", "employees:edit"] and role["isSystem"] is False
    assert role["userCount"] == 0 and role["id"].startswith("role_")
    assert (await client.get(f"/roles/{role['id']}")).json()["name"] == "HR Manager"
    r = await client.patch(f"/roles/{role['id']}",
                           json={"name": "HR Lead", "permissions": ["assets:view"]})
    assert r.status_code == 200 and r.json()["name"] == "HR Lead"
    assert r.json()["permissions"] == ["assets:view"] and r.json()["description"] == "People ops"
    assert (await client.delete(f"/roles/{role['id']}")).status_code == 204
    assert (await client.get(f"/roles/{role['id']}")).status_code == 404


async def test_role_validation(client):
    r = await client.post("/roles",
                          json={"name": "Bad", "permissions": ["employees:view", "nope:view", "x"]})
    assert r.status_code == 422 and "nope:view" in err(r)["fields"]["permissions"]
    role = await mk_role(client, "Okay")
    r = await client.patch(f"/roles/{role['id']}", json={"permissions": ["employees:fly"]})
    assert r.status_code == 422 and "permissions" in err(r)["fields"]
    r = await client.post("/roles", json={"name": "  ", "permissions": []})
    assert r.status_code == 422 and "name" in err(r)["fields"]
    r = await client.post("/roles", json={"name": "E", "permissions": ["helpdesk:export"]})
    assert r.status_code == 422  # export exists only for employees/assets/recruitment


async def test_role_name_unique_case_insensitive(client):
    await mk_role(client, "Auditor")
    r = await client.post("/roles", json={"name": "auditor", "permissions": []})
    assert r.status_code == 409 and "name" in err(r)["fields"]
    other = await mk_role(client, "Other")
    r = await client.patch(f"/roles/{other['id']}", json={"name": "AUDITOR"})
    assert r.status_code == 409 and "name" in err(r)["fields"]
    assert (await client.patch(f"/roles/{other['id']}", json={"name": "OTHER"})).status_code == 200
    r = await client.post("/roles", json={"name": "super admin", "permissions": []})
    assert r.status_code == 409


async def test_system_role_protected(client):
    r = await client.get(f"/roles/{SUPER_ADMIN_ROLE_ID}")
    assert r.json()["isSystem"] is True and r.json()["permissions"] == ALL_PERMISSIONS
    assert r.json()["userCount"] == 1
    for body in ({"name": "Boss"}, {"permissions": ["employees:view"]}):
        r = await client.patch(f"/roles/{SUPER_ADMIN_ROLE_ID}", json=body)
        assert r.status_code == 409 and err(r)["code"] == "system_role_protected"
    r = await client.delete(f"/roles/{SUPER_ADMIN_ROLE_ID}")
    assert r.status_code == 409 and err(r)["code"] == "system_role_protected"
    # round-tripping the unchanged form (and editing the description) is allowed
    r = await client.patch(
        f"/roles/{SUPER_ADMIN_ROLE_ID}",
        json={"name": "Super Admin", "permissions": ALL_PERMISSIONS, "description": "Root"},
    )
    assert r.status_code == 200 and r.json()["description"] == "Root"


async def test_super_admin_resolves_full_catalog_dynamically(client, monkeypatch):
    """A permission added to the catalog later is granted without touching the role row."""
    import app.api.deps as deps

    extra = "future:view"
    monkeypatch.setattr(deps, "ALL_PERMISSION_SET", frozenset(ALL_PERMISSIONS) | {extra})
    monkeypatch.setattr("app.models.user.ALL_PERMISSIONS", ALL_PERMISSIONS + [extra])
    assert extra in (await client.get("/me")).json()["permissions"]


async def test_role_in_use_cannot_be_deleted(client):
    role = await mk_role(client, "Temp")
    u = await mk_user(client, role["id"])
    r = await client.delete(f"/roles/{role['id']}")
    assert r.status_code == 409 and err(r)["code"] == "role_in_use"
    assert (await client.get(f"/roles/{role['id']}")).json()["userCount"] == 1
    await client.delete(f"/users/{u['id']}")
    assert (await client.delete(f"/roles/{role['id']}")).status_code == 204


async def test_role_list_search_pagination_and_user_count(client):
    for n in ("Alpha", "Beta", "Alphabet"):
        await mk_role(client, n)
    r = await client.get("/roles", params={"search": "alph", "sort": "name"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"data", "meta"} and body["meta"] == {"total": 2, "page": 1, "pageSize": 20}
    assert [x["name"] for x in body["data"]] == ["Alpha", "Alphabet"]
    r = await client.get("/roles", params={"pageSize": 2, "page": 2, "sort": "name"})
    assert r.json()["meta"] == {"total": 5, "page": 2, "pageSize": 2}  # + Super Admin, Employee
    assert len(r.json()["data"]) == 2
    assert (await client.get("/roles", params={"pageSize": 201})).status_code == 422
    sa = next(x for x in (await client.get("/roles")).json()["data"] if x["id"] == SUPER_ADMIN_ROLE_ID)
    assert sa["userCount"] == 1


# ---- users -------------------------------------------------------------------------------
async def test_user_crud_and_shape(client):
    role = await mk_role(client, "Support")
    u = await mk_user(client, role["id"], email="Jane@Example.com")
    assert set(u) == {"id", "username", "name", "email", "roleId", "role", "status",
                      "mustChangePassword", "lastLoginAt", "employeeId", "createdAt", "updatedAt"}
    assert u["role"] == {"id": role["id"], "name": "Support"} and u["email"] == "jane@example.com"
    assert u["status"] == "active" and u["lastLoginAt"] is None and u["employeeId"] is None
    assert u["createdAt"].endswith(("Z", "+00:00"))
    got = await client.get(f"/users/{u['id']}")
    assert got.status_code == 200 and got.json() == u

    r = await client.patch(f"/users/{u['id']}",
                           json={"name": "Jane Q", "email": None, "status": "disabled"})
    assert r.status_code == 200
    assert r.json()["name"] == "Jane Q" and r.json()["email"] is None
    assert r.json()["status"] == "disabled"
    assert (await client.delete(f"/users/{u['id']}")).status_code == 204
    assert (await client.get(f"/users/{u['id']}")).status_code == 404


async def test_user_defaults(client):
    role = await mk_role(client)
    r = await client.post("/users", json={"username": "newbie", "name": "N",
                                          "roleId": role["id"], "password": PW})
    assert r.status_code == 201
    assert r.json()["mustChangePassword"] is True and r.json()["status"] == "active"


async def test_created_user_can_log_in(client, anon):
    role = await mk_role(client, "Login", ["employees:view"])
    await mk_user(client, role["id"], "canlogin", mustChangePassword=True)
    r = await anon.post("/auth/login", json={"username": "canlogin", "password": PW})
    assert r.status_code == 200 and r.json()["user"]["mustChangePassword"] is True
    assert r.json()["user"]["permissions"] == ["employees:view"]


async def test_user_validation(client):
    role = await mk_role(client)
    base = {"username": "valid.user", "name": "V", "roleId": role["id"], "password": PW}
    for bad, field in [({"username": "ab"}, "username"), ({"username": "bad name"}, "username"),
                       ({"username": "x" * 51}, "username"), ({"username": "bad$"}, "username"),
                       ({"password": "short"}, "password"), ({"email": "not-an-email"}, "email"),
                       ({"status": "banned"}, "status"), ({"roleId": "role_missing"}, "roleId"),
                       ({"employeeId": "emp_missing"}, "employeeId")]:
        r = await client.post("/users", json={**base, **bad})
        assert r.status_code == 422, bad
        assert field in err(r)["fields"], (bad, r.text)
    r = await client.post("/users", json={**base, "username": "UPPER.Case"})
    assert r.status_code == 201 and r.json()["username"] == "upper.case"


async def test_user_duplicates(client):
    role = await mk_role(client)
    await mk_user(client, role["id"], "taken", email="a@x.com")
    r = await client.post("/users", json={"username": "TAKEN", "name": "D", "roleId": role["id"],
                                          "password": PW, "email": "b@x.com"})
    assert r.status_code == 409 and "username" in err(r)["fields"]
    r = await client.post("/users", json={"username": "other", "name": "D", "roleId": role["id"],
                                          "password": PW, "email": "A@X.com"})
    assert r.status_code == 409 and "email" in err(r)["fields"]
    u2 = await mk_user(client, role["id"], "second")
    r = await client.patch(f"/users/{u2['id']}", json={"email": "a@x.com"})
    assert r.status_code == 409 and "email" in err(r)["fields"]
    await mk_user(client, role["id"], "noemail1")  # several users without email are fine
    await mk_user(client, role["id"], "noemail2")


async def test_user_links_employee(client, make):
    emp = await make.employee()
    role = await mk_role(client)
    u = await mk_user(client, role["id"], employeeId=emp["id"])
    assert u["employeeId"] == emp["id"]
    r = await client.patch(f"/users/{u['id']}", json={"employeeId": None})
    assert r.status_code == 200 and r.json()["employeeId"] is None
    r = await client.patch(f"/users/{u['id']}", json={"name": None})
    assert r.status_code == 422 and "name" in err(r)["fields"]
    r = await client.patch(f"/users/{u['id']}", json={"roleId": "role_missing"})
    assert r.status_code == 422 and "roleId" in err(r)["fields"]


async def test_user_list_filters_search_sort_pagination(client):
    r1, r2 = await mk_role(client, "R1"), await mk_role(client, "R2")
    await mk_user(client, r1["id"], "alice", name="Alice A", email="alice@corp.com")
    await mk_user(client, r1["id"], "bob", name="Bob B")
    carol = await mk_user(client, r2["id"], "carol", name="Carol C")
    await client.patch(f"/users/{carol['id']}", json={"status": "disabled"})

    def names(resp):
        assert resp.status_code == 200, resp.text
        return [u["username"] for u in resp.json()["data"]]

    r = await client.get("/users", params={"sort": "username"})
    assert names(r) == ["alice", "bob", "carol", "superadmin"]
    assert r.json()["meta"] == {"total": 4, "page": 1, "pageSize": 20}
    by_role = await client.get("/users", params={"roleId": r1["id"], "sort": "username"})
    assert names(by_role) == ["alice", "bob"]
    assert names(await client.get("/users", params={"status": "disabled"})) == ["carol"]
    assert names(await client.get("/users", params={"search": "CORP"})) == ["alice"]
    assert names(await client.get("/users", params={"search": "bob b"})) == ["bob"]
    desc = await client.get("/users", params={"sort": "-username", "pageSize": 2})
    assert names(desc) == ["superadmin", "carol"]
    p2 = await client.get("/users", params={"sort": "-username", "pageSize": 2, "page": 2})
    assert names(p2) == ["bob", "alice"] and p2.json()["meta"]["page"] == 2
    # sorting by a column that is not whitelisted is ignored, never honoured
    assert (await client.get("/users", params={"sort": "passwordHash"})).status_code == 200
    assert (await client.get("/users", params={"sort": "role"})).status_code == 200


async def test_reset_password(client, anon, login):
    role = await mk_role(client)
    u = await mk_user(client, role["id"], "resetme")
    old = await login("resetme", PW)
    await asyncio.sleep(1.1)
    r = await client.post(f"/users/{u['id']}/reset-password", json={"newPassword": "TempPass#9"})
    assert r.status_code == 204
    assert (await client.get(f"/users/{u['id']}")).json()["mustChangePassword"] is True
    assert (await anon.get("/me", headers=old)).status_code == 401  # outstanding token cut off
    assert (await anon.post("/auth/login", json={"username": "resetme", "password": PW})).status_code == 401
    r = await anon.post("/auth/login", json={"username": "resetme", "password": "TempPass#9"})
    assert r.status_code == 200 and r.json()["user"]["mustChangePassword"] is True
    short = await client.post(f"/users/{u['id']}/reset-password", json={"newPassword": "x"})
    assert short.status_code == 422
    assert (await client.post("/users/usr_nope/reset-password", json={"newPassword": PW})).status_code == 404


# ---- guards ---------------------------------------------------------------------------------
async def test_last_super_admin_cannot_be_disabled_deleted_or_demoted(client, login):
    """With a second Super Admin the changes are allowed; with only one left they are refused."""
    me = (await client.get("/me")).json()
    sa2 = await mk_user(client, SUPER_ADMIN_ROLE_ID, "boss2")
    plain = await mk_role(client, "Plain")

    # two active Super Admins: demoting boss2 is fine, and so is restoring it
    r = await client.patch(f"/users/{sa2['id']}", json={"roleId": plain["id"]})
    assert r.status_code == 200
    r = await client.patch(f"/users/{sa2['id']}", json={"roleId": SUPER_ADMIN_ROLE_ID})
    assert r.status_code == 200
    # boss2 acts on the original (the original is *another* Super Admin, not self)
    h2 = await login("boss2", PW)
    assert (await client.patch(f"/users/{me['id']}", json={"status": "disabled"}, headers=h2)).status_code == 200
    # now boss2 is the only active one: nothing may remove it (acting as itself or via the original)
    r = await client.patch(f"/users/{sa2['id']}", json={"roleId": plain["id"]}, headers=h2)
    assert r.status_code == 409 and err(r)["code"] == "last_super_admin"
    r = await client.patch(f"/users/{sa2['id']}", json={"status": "disabled"}, headers=h2)
    assert r.status_code == 409 and err(r)["code"] in ("last_super_admin", "cannot_modify_self")
    r = await client.delete(f"/users/{sa2['id']}", headers=h2)
    assert r.status_code == 409


async def test_last_super_admin_guard_when_acted_on_by_other_admin(client, login, engine):
    """An actor with users:* (non Super Admin cannot touch SAs), so verify via direct DB state:
    only one active Super Admin + a disabled one -> the active one is still 'last'."""
    me = (await client.get("/me")).json()
    sa2 = await mk_user(client, SUPER_ADMIN_ROLE_ID, "boss2")
    await client.patch(f"/users/{sa2['id']}", json={"status": "disabled"})  # disabled SAs don't count
    plain = await mk_role(client, "Plain")
    r = await client.patch(f"/users/{me['id']}", json={"roleId": plain["id"]})
    assert r.status_code == 409 and err(r)["code"] == "last_super_admin"
    r = await client.delete(f"/users/{me['id']}")
    assert r.status_code == 409


async def test_cannot_disable_or_delete_self(client, login):
    h, user = await as_user(login, client, ["users:view", "users:edit", "users:delete"])
    r = await client.patch(f"/users/{user['id']}", json={"status": "disabled"}, headers=h)
    assert r.status_code == 409 and err(r)["code"] == "cannot_modify_self"
    r = await client.delete(f"/users/{user['id']}", headers=h)
    assert r.status_code == 409 and err(r)["code"] == "cannot_modify_self"
    r = await client.patch(f"/users/{user['id']}", json={"name": "Me Again"}, headers=h)
    assert r.status_code == 200  # other self-edits are fine


async def test_only_super_admin_can_assign_or_modify_super_admin(client, login):
    h, _ = await as_user(login, client, ["users:view", "users:create", "users:edit", "users:delete"])
    plain = await mk_role(client, "Plain")
    target = await mk_user(client, plain["id"], "target")
    me = (await client.get("/me")).json()

    r = await client.post("/users", headers=h, json={"username": "sneaky", "name": "S", "password": PW,
                                                    "roleId": SUPER_ADMIN_ROLE_ID})
    assert r.status_code == 403 and err(r)["code"] == "super_admin_required"
    r = await client.patch(f"/users/{target['id']}", headers=h, json={"roleId": SUPER_ADMIN_ROLE_ID})
    assert r.status_code == 403 and err(r)["code"] == "super_admin_required"
    for call in (
        client.patch(f"/users/{me['id']}", headers=h, json={"name": "Hacked"}),
        client.delete(f"/users/{me['id']}", headers=h),
        client.post(f"/users/{me['id']}/reset-password", headers=h, json={"newPassword": "Hacked#1234"}),
    ):
        r = await call
        assert r.status_code == 403 and err(r)["code"] == "super_admin_required"
    r = await client.patch(f"/users/{target['id']}", json={"roleId": SUPER_ADMIN_ROLE_ID})
    assert r.status_code == 200 and r.json()["role"]["name"] == "Super Admin"


# ---- security / cross-cutting ---------------------------------------------------------------------
async def test_no_secrets_in_any_response(client):
    role = await mk_role(client)
    await mk_user(client, role["id"], "carl")
    for path in ("/users", "/users/usr_superadmin", "/me", "/roles", "/permissions"):
        text = (await client.get(path)).text.lower()
        assert "argon2" not in text and "passwordhash" not in text and "password_hash" not in text, path


async def test_validation_errors_do_not_echo_password(client):
    role = await mk_role(client)
    secret = "SuperSecret-Value-123"
    r = await client.post("/users", json={"username": "ab", "name": "x", "roleId": role["id"],
                                          "password": secret})
    assert r.status_code == 422 and secret not in r.text
    r = await client.post("/auth/change-password", json={"currentPassword": secret, "newPassword": "a"})
    assert secret not in r.text


async def test_audit_log_events(client, anon, caplog):
    with caplog.at_level(logging.INFO, logger="audit"):
        caplog.set_level(logging.INFO, logger="audit")
        await anon.post("/auth/login", json={"username": "superadmin", "password": "bad"})
        await anon.post("/auth/login", json={"username": "superadmin", "password": "admin123"})
        role = await mk_role(client, "Logged")
        u = await mk_user(client, role["id"], "logme")
        await client.post(f"/users/{u['id']}/reset-password", json={"newPassword": "AnotherPw#1"})
        await client.delete(f"/users/{u['id']}")
        await client.delete(f"/roles/{role['id']}")
    text = "\n".join(r.getMessage() for r in caplog.records if r.name == "audit")
    for ev in ("login_failure", "login_success", "role_created", "user_created", "password_reset",
               "user_deleted", "role_deleted"):
        assert f"event={ev}" in text, ev
    assert "admin123" not in text and "AnotherPw" not in text and PW not in text


async def test_cors_allows_authorization_header(anon):
    r = await anon.options(
        "http://test/api/v1/users",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET",
                 "Access-Control-Request-Headers": "authorization,content-type"},
    )
    assert r.status_code == 200
    assert "authorization" in r.headers["access-control-allow-headers"].lower()
    assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
    r = await anon.options(
        "http://test/api/v1/users",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
    )
    assert "access-control-allow-origin" not in r.headers
