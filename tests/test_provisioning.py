import csv
import io

import pytest

from app.core.security import valid_username
from app.services.provisioning import (
    PASSWORD_LENGTH,
    generate_password,
    pick_username,
    sanitize_username,
)


def err(r):
    return r.json()["error"]


# ---- helpers (pure) --------------------------------------------------------------------------
@pytest.mark.parametrize("source,expected", [
    ("Jane.Doe", "jane.doe"), ("jane+tag", "jane.tag"), ("..jane..", "jane"), ("Ünïcode", "n.code"),
    ("a b c", "a.b.c"), ("x" * 80, "x" * 50), ("--", ""),
])
def test_sanitize_username(source, expected):
    assert sanitize_username(source) == expected


def test_pick_username_is_always_valid_and_unique():
    assert pick_username("jane.doe", "E1", set()) == "jane.doe"
    assert pick_username("jane.doe", "E1", {"jane.doe"}) == "jane.doe2"
    assert pick_username("jane.doe", "E1", {"jane.doe", "jane.doe2"}) == "jane.doe3"
    assert pick_username("jd", "E-1042", set()) == "e-1042"      # too short: use the employee code
    assert pick_username("x", "1", set()) == "user.1"           # nothing usable at all
    long_taken = {"a" * 50}
    got = pick_username("a" * 60, "E1", long_taken)
    assert got == "a" * 49 + "2" and len(got) == 50
    for args in (("Jane.Doe", "E1"), ("--", "--"), ("é", "é")):
        assert valid_username(pick_username(*args, set()))


def test_generated_passwords_are_safe_to_hand_out():
    pws = {generate_password() for _ in range(200)}
    assert len(pws) == 200  # no repeats
    for pw in pws:
        assert len(pw) == PASSWORD_LENGTH and pw.isalnum()
        assert not set(pw) & set("0O1lI")  # no look-alikes
    assert 8 <= PASSWORD_LENGTH <= 128


# ---- endpoint ---------------------------------------------------------------------------------
async def mk_people(make, n=3, prefix="p"):
    dep = await make.department(f"Dep-{prefix}")
    team = await make.team(dep["id"], f"Team-{prefix}")
    return [await make.employee(dep, team, firstName=f"F{i}", email=f"{prefix}{i}.x@corp.com") for i in range(n)]


async def provision(client, **body):
    return await client.post("/users/provision", json=body)


async def user_total(client):
    return (await client.get("/users", params={"pageSize": 1})).json()["meta"]["total"]


async def test_dry_run_previews_without_creating_anything(client, make):
    people = await mk_people(make, 2)
    before = await user_total(client)
    r = await provision(client, dryRun=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["dryRun"] is True and body["remaining"] == 0 and body["skipped"] == []
    assert {c["employeeId"] for c in body["created"]} == {p["id"] for p in people}
    assert all(c["temporaryPassword"] is None and c["userId"] is None for c in body["created"])
    assert {c["username"] for c in body["created"]} == {"p0.x", "p1.x"}
    assert await user_total(client) == before


async def test_provisioning_creates_employee_accounts_that_must_change_their_password(client, anon, make, login):
    people = await mk_people(make, 2)
    r = await provision(client)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"  # the body carries one-time passwords
    created = {c["employeeId"]: c for c in r.json()["created"]}
    assert set(created) == {p["id"] for p in people}

    c = created[people[0]["id"]]
    assert c["username"] == "p0.x" and c["email"] == "p0.x@corp.com" and len(c["temporaryPassword"]) == PASSWORD_LENGTH
    u = (await client.get(f"/users/{c['userId']}")).json()
    assert (u["role"]["id"], u["employeeId"], u["status"], u["mustChangePassword"]) == (
        "role_employee", people[0]["id"], "active", True)
    assert u["email"] == "p0.x@corp.com" and u["name"] == "F0 " + people[0]["lastName"]

    # first login works with the temporary password, but nothing else until it is changed
    login_r = await anon.post("/auth/login", json={"username": c["username"], "password": c["temporaryPassword"]})
    assert login_r.status_code == 200 and login_r.json()["user"]["mustChangePassword"] is True
    assert login_r.json()["user"]["employeeId"] == people[0]["id"]
    h = {"Authorization": f"Bearer {login_r.json()['accessToken']}"}
    blocked = await anon.get("/me/profile", headers=h)
    assert blocked.status_code == 403 and err(blocked)["code"] == "password_change_required"
    r = await anon.post("/auth/change-password", headers=h,
                        json={"currentPassword": c["temporaryPassword"], "newPassword": "Brand-new-pw-1"})
    assert r.status_code == 200, r.text  # returns a fresh session
    assert r.json()["user"]["mustChangePassword"] is False
    h2 = await login(c["username"], "Brand-new-pw-1")
    me = await anon.get("/me/profile", headers=h2)
    assert me.status_code == 200 and me.json()["id"] == people[0]["id"]
    # an Employee-role account has no HR access
    assert (await anon.get("/employees", headers=h2)).status_code == 403


async def test_provisioning_is_idempotent(client, make):
    await mk_people(make, 2)
    first = (await provision(client)).json()
    assert len(first["created"]) == 2
    again = await provision(client)
    assert again.json()["created"] == [] and again.json()["skipped"] == [] and again.json()["remaining"] == 0
    total = await user_total(client)
    assert (await provision(client)).status_code == 200 and await user_total(client) == total
    late = (await mk_people(make, 1, prefix="late"))[0]  # a later joiner
    r = (await provision(client)).json()
    assert [c["employeeId"] for c in r["created"]] == [late["id"]]


async def test_explicit_employee_ids_report_why_someone_was_skipped(client, make, world):
    inactive = await make.employee(status="inactive")
    offboarding = await make.employee(status="offboarding")
    fresh = (await mk_people(make, 1, prefix="ok"))[0]
    r = await provision(client, employeeIds=[fresh["id"], world.bob.id, inactive["id"], offboarding["id"], "emp_nope"])
    body = r.json()
    assert [c["employeeId"] for c in body["created"]] == [fresh["id"]]
    reasons = {s["employeeId"]: s["reason"] for s in body["skipped"]}
    assert reasons == {
        world.bob.id: "already has an account",
        inactive["id"]: "status 'inactive' is not eligible",
        offboarding["id"]: "status 'offboarding' is not eligible",
        "emp_nope": "employee not found",
    }
    assert {s["employeeName"] for s in body["skipped"] if s["employeeId"] == "emp_nope"} == {None}


async def test_username_and_email_collisions(client, make):
    dep = await make.department("Collide")
    team = await make.team(dep["id"], "T")
    a = await make.employee(dep, team, email="sam@a.com")
    b = await make.employee(dep, team, email="Sam@B.com")
    c = await make.employee(dep, team, email="no-at-sign")
    d = await make.employee(dep, team, email="taken@corp.com")
    await client.post("/users", json={"username": "sam", "name": "Existing", "password": "Passw0rd!x",
                                      "roleId": "role_employee", "email": "someone.else@corp.com"})
    await client.post("/users", json={"username": "other", "name": "Holder", "password": "Passw0rd!x",
                                      "roleId": "role_employee", "email": "TAKEN@corp.com"})
    body = (await provision(client)).json()
    got = {x["employeeId"]: x["username"] for x in body["created"]}
    # 'sam' exists, so the two newcomers are numbered (in employee-code order, whichever that is)
    assert {got[a["id"]], got[b["id"]]} == {"sam2", "sam3"}
    assert {c_["email"] for c_ in body["created"]} >= {"sam@a.com", "sam@b.com"}  # emails lowercased
    reasons = {s["employeeId"]: s["reason"] for s in body["skipped"]}
    assert reasons[c["id"]] == "employee has no usable email"
    assert reasons[d["id"]] == "email already used by another account"


async def test_role_choice(client, make):
    await mk_people(make, 1)
    r = await provision(client, roleId="role_super_admin")
    assert r.status_code == 422 and "roleId" in err(r)["fields"]
    r = await provision(client, roleId="role_nope")
    assert r.status_code == 422
    role = (await client.post("/roles", json={"name": "Staff", "permissions": ["holidays:create"]})).json()
    body = (await provision(client, roleId=role["id"])).json()
    assert (await client.get(f"/users/{body['created'][0]['userId']}")).json()["role"]["id"] == role["id"]


async def test_batches_are_capped_and_continue_on_the_next_call(client, make, monkeypatch):
    monkeypatch.setattr("app.api.v1.users.MAX_PER_CALL", 2)
    await mk_people(make, 5)
    r1 = (await provision(client)).json()
    assert len(r1["created"]) == 2 and r1["remaining"] == 3
    r2 = (await provision(client)).json()
    assert len(r2["created"]) == 2 and r2["remaining"] == 1
    r3 = (await provision(client)).json()
    assert len(r3["created"]) == 1 and r3["remaining"] == 0
    names = [c["username"] for r in (r1, r2, r3) for c in r["created"]]
    assert len(set(names)) == 5


async def test_csv_download(client, make):
    people = await mk_people(make, 2)
    await make.employee(email="broken")
    r = await client.post("/users/provision", params={"format": "csv"}, json={})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.headers["content-type"].startswith("text/csv")
    assert 'filename="provisioned-users.csv"' in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    ok = [x for x in rows if x["result"] == "created"]
    assert {x["employeeId"] for x in ok} == {p["id"] for p in people}
    assert all(len(x["temporaryPassword"]) == PASSWORD_LENGTH and x["username"] for x in ok)  # no `'` guard in the way
    skipped = [x for x in rows if x["result"] == "skipped"]
    assert len(skipped) == 1 and skipped[0]["reason"] == "employee has no usable email" and not skipped[0]["temporaryPassword"]
    # the passwords in the file really log in
    assert (await client.post("/auth/login", json={"username": ok[0]["username"], "password": ok[0]["temporaryPassword"]})).status_code == 200


async def test_only_users_with_users_create_may_provision(client, anon, login, make):
    await mk_people(make, 1)
    role = (await client.post("/roles", json={"name": "Viewer-ish", "permissions": ["users:view", "employees:view"]})).json()
    await client.post("/users", json={"username": "viewerish", "name": "V", "roleId": role["id"],
                                      "password": "Passw0rd!x", "mustChangePassword": False})
    h = await login("viewerish", "Passw0rd!x")
    r = await anon.post("/users/provision", headers=h, json={})
    assert r.status_code == 403 and "users:create" in err(r)["message"]
    assert (await anon.post("/users/provision", headers=h, json={"dryRun": True})).status_code == 403


async def test_provision_request_validation(client):
    r = await provision(client, employeeIds=["e"] * 201)
    assert r.status_code == 422 and "employeeIds" in err(r)["fields"]
    assert (await provision(client, dryRun="maybe")).status_code == 422
    assert (await client.post("/users/provision", params={"format": "xml"}, json={})).status_code == 422
