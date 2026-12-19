import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.appraisal import Appraisal

PW = "Passw0rd!x"
CYCLE = {
    "name": "H1 2026", "type": "half_yearly", "periodStart": "2026-01-01", "periodEnd": "2026-06-30",
    "selfDue": "2026-07-10", "managerDue": "2026-07-20",
}


def err(r):
    return r.json()["error"]


async def mk_cycle(client, **kw):
    r = await client.post("/appraisal-cycles", json={**CYCLE, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def as_user(login, client, permissions, username="actor"):
    role = await client.post("/roles", json={"name": f"R-{username}", "permissions": permissions})
    assert role.status_code == 201, role.text
    r = await client.post("/users", json={
        "username": username, "name": "Test User", "roleId": role.json()["id"], "password": PW,
        "mustChangePassword": False,
    })
    assert r.status_code == 201, r.text
    return await login(username, PW)


async def appraisals_of(engine, cycle_id):
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        return list((await db.execute(select(Appraisal).where(Appraisal.cycle_id == cycle_id))).scalars())


# ---- create / validate -------------------------------------------------------------
async def test_create_cycle_shape_and_defaults(client):
    c = await mk_cycle(client)
    assert set(c) == {"id", "createdAt", "updatedAt", "name", "type", "periodStart", "periodEnd",
                      "selfDue", "managerDue", "status", "launchedAt", "closedAt", "releasedAt",
                      "appraisalCount"}
    assert c["id"].startswith("apc_") and c["status"] == "draft" and c["appraisalCount"] == 0
    assert (c["launchedAt"], c["closedAt"], c["releasedAt"]) == (None, None, None)
    assert c["name"] == "H1 2026" and c["periodStart"] == "2026-01-01"


async def test_cycle_date_rules_report_every_bad_field(client):
    r = await client.post("/appraisal-cycles", json={
        **CYCLE, "periodEnd": "2026-01-01", "selfDue": "2025-12-31", "managerDue": "2025-12-30"})
    assert r.status_code == 422 and err(r)["code"] == "validation_error"
    assert set(err(r)["fields"]) == {"periodEnd", "selfDue", "managerDue"}
    # deadlines may be after the period ends; equal deadlines are fine
    await mk_cycle(client, selfDue="2026-08-01", managerDue="2026-08-01")


@pytest.mark.parametrize("bad,field", [
    ({"type": "monthly"}, "type"),
    ({"name": "   "}, "name"),
    ({"name": "x" * 151}, "name"),
    ({"periodStart": "01/01/2026"}, "periodStart"),
    ({"periodStart": "2026-01-01T00:00:00"}, "periodStart"),
    ({"selfDue": None}, "selfDue"),
])
async def test_cycle_field_validation(client, bad, field):
    r = await client.post("/appraisal-cycles", json={**CYCLE, **bad})
    assert r.status_code == 422 and field in err(r)["fields"], r.text


async def test_cycle_name_unique_case_insensitive(client):
    await mk_cycle(client)
    r = await client.post("/appraisal-cycles", json={
        **CYCLE, "name": "h1 2026", "type": "yearly", "periodStart": "2027-01-01",
        "periodEnd": "2027-12-31", "selfDue": "2028-01-10", "managerDue": "2028-01-20"})
    assert r.status_code == 422 and "name" in err(r)["fields"]


async def test_same_type_cycles_cannot_overlap_other_types_can(client):
    await mk_cycle(client)  # half-yearly 2026-01-01 .. 2026-06-30
    r = await client.post("/appraisal-cycles", json={**CYCLE, "name": "Overlap", "periodStart": "2026-06-30",
                                                    "periodEnd": "2026-12-31"})
    assert r.status_code == 422 and "H1 2026" in err(r)["fields"]["periodStart"]
    # a different type may cover the same dates; an adjacent same-type cycle is fine
    await mk_cycle(client, name="Q1 2026", type="quarterly", periodEnd="2026-03-31")
    await mk_cycle(client, name="H2 2026", periodStart="2026-07-01", periodEnd="2026-12-31",
                   selfDue="2027-01-10", managerDue="2027-01-20")


# ---- read ----------------------------------------------------------------------------
async def test_list_filters_sort_and_get(client):
    a = await mk_cycle(client, name="A", periodStart="2026-01-01", periodEnd="2026-03-31", type="quarterly")
    b = await mk_cycle(client, name="B", periodStart="2026-04-01", periodEnd="2026-06-30", type="quarterly")
    c = await mk_cycle(client, name="C", type="yearly", periodStart="2025-01-01", periodEnd="2025-12-31",
                       selfDue="2026-01-10", managerDue="2026-01-20")
    r = await client.get("/appraisal-cycles")
    assert r.status_code == 200 and r.json()["meta"] == {"page": 1, "pageSize": 20, "total": 3}
    assert [x["name"] for x in r.json()["data"]] == ["B", "A", "C"]  # default: newest period first
    r = await client.get("/appraisal-cycles", params={"type": "quarterly", "sort": "name"})
    assert [x["name"] for x in r.json()["data"]] == ["A", "B"]
    assert (await client.get("/appraisal-cycles", params={"status": "open"})).json()["meta"]["total"] == 0
    assert (await client.get("/appraisal-cycles", params={"status": "bogus"})).status_code == 422
    assert (await client.get("/appraisal-cycles", params={"search": "c"})).json()["data"][0]["id"] == c["id"]
    assert (await client.get(f"/appraisal-cycles/{b['id']}")).json()["name"] == "B"
    assert a["id"] != b["id"]
    r = await client.get("/appraisal-cycles/apc_nope")
    assert r.status_code == 404 and err(r)["code"] == "not_found"


# ---- edit / delete -------------------------------------------------------------------
async def test_patch_draft_then_open_freezes_type_and_period(client, make):
    await make.employee()
    c = await mk_cycle(client)
    r = await client.patch(f"/appraisal-cycles/{c['id']}", json={
        "name": "Renamed", "type": "yearly", "periodEnd": "2026-12-31"})
    assert r.status_code == 200 and (r.json()["name"], r.json()["type"]) == ("Renamed", "yearly")
    # cross-field checks use the merged values
    r = await client.patch(f"/appraisal-cycles/{c['id']}", json={"selfDue": "2025-01-01"})
    assert r.status_code == 422 and "selfDue" in err(r)["fields"]
    r = await client.patch(f"/appraisal-cycles/{c['id']}", json={"name": None})
    assert r.status_code == 422 and "name" in err(r)["fields"]

    assert (await client.post(f"/appraisal-cycles/{c['id']}/launch")).status_code == 200
    r = await client.patch(f"/appraisal-cycles/{c['id']}", json={"type": "quarterly", "periodStart": "2026-02-01"})
    assert r.status_code == 422 and set(err(r)["fields"]) == {"type", "periodStart"}
    # re-sending unchanged frozen values is fine; deadlines and name stay editable
    r = await client.patch(f"/appraisal-cycles/{c['id']}", json={
        "type": "yearly", "periodStart": "2026-01-01", "managerDue": "2026-09-01", "name": "Open rename"})
    assert r.status_code == 200 and r.json()["managerDue"] == "2026-09-01"

    await client.post(f"/appraisal-cycles/{c['id']}/close")
    r = await client.patch(f"/appraisal-cycles/{c['id']}", json={"name": "Nope"})
    assert r.status_code == 409 and err(r)["code"] == "cycle_locked"


async def test_patch_checks_overlap_and_name_against_other_cycles(client):
    await mk_cycle(client, name="One")
    two = await mk_cycle(client, name="Two", periodStart="2026-07-01", periodEnd="2026-12-31",
                         selfDue="2027-01-10", managerDue="2027-01-20")
    r = await client.patch(f"/appraisal-cycles/{two['id']}", json={"periodStart": "2026-06-01"})
    assert r.status_code == 422 and "periodStart" in err(r)["fields"]
    r = await client.patch(f"/appraisal-cycles/{two['id']}", json={"name": "ONE"})
    assert r.status_code == 422 and "name" in err(r)["fields"]
    assert (await client.patch(f"/appraisal-cycles/{two['id']}", json={"name": "TWO"})).status_code == 200


async def test_only_a_draft_cycle_can_be_deleted(client, make):
    await make.employee()
    draft, live = await mk_cycle(client), await mk_cycle(client, name="Live", type="yearly")
    assert (await client.post(f"/appraisal-cycles/{live['id']}/launch")).status_code == 200
    r = await client.delete(f"/appraisal-cycles/{live['id']}")
    assert r.status_code == 409 and err(r)["code"] == "cycle_not_draft"
    assert (await client.delete(f"/appraisal-cycles/{draft['id']}")).status_code == 204
    assert (await client.delete(f"/appraisal-cycles/{draft['id']}")).status_code == 404


# ---- state machine + launch -----------------------------------------------------------
async def test_state_machine_and_timestamps(client, make):
    await make.employee()
    c = await mk_cycle(client)
    url = f"/appraisal-cycles/{c['id']}"
    for verb in ("close", "release"):  # not allowed from draft
        r = await client.post(f"{url}/{verb}")
        assert r.status_code == 409 and err(r)["code"] == "invalid_transition", verb

    r = await client.post(f"{url}/launch")
    assert r.status_code == 200 and r.json()["cycle"]["status"] == "open"
    assert r.json()["cycle"]["launchedAt"] is not None
    for verb in ("launch", "release"):
        assert (await client.post(f"{url}/{verb}")).status_code == 409, verb

    r = await client.post(f"{url}/close")
    assert r.status_code == 200 and r.json()["status"] == "closed" and r.json()["closedAt"]
    r = await client.post(f"{url}/release")  # its appraisal was never finalized
    assert r.status_code == 409 and err(r)["code"] == "appraisals_pending"
    assert "1 of 1" in err(r)["message"]
    r = await client.post(f"{url}/release", params={"force": True})
    assert r.status_code == 200 and r.json()["status"] == "released" and r.json()["releasedAt"]
    for verb in ("launch", "close", "release"):
        assert (await client.post(f"{url}/{verb}")).status_code == 409, verb
    for verb in ("launch", "close", "release"):
        assert (await client.post(f"/appraisal-cycles/apc_nope/{verb}")).status_code == 404


async def test_launch_creates_appraisals_for_eligible_employees_only(client, make, engine):
    dep = await make.department("People")
    team = await make.team(dep["id"], "Core")
    boss = await make.employee(dep, team, joinDate="2020-01-01")
    report = await make.employee(dep, team, managerId=boss["id"])
    probation = await make.employee(dep, team, status="probation", managerId=boss["id"])
    # not eligible: wrong status, joined after the period, left before it
    await make.employee(dep, team, status="inactive")
    await make.employee(dep, team, status="onboarding")
    await make.employee(dep, team, joinDate="2026-06-30")  # on the last day: eligible
    await make.employee(dep, team, joinDate="2026-07-01")
    await make.employee(dep, team, exitDate="2025-12-31")
    on_last_day = await make.employee(dep, team, exitDate="2026-01-01")  # left on day 1: still eligible

    c = await mk_cycle(client)
    r = await client.post(f"/appraisal-cycles/{c['id']}/launch")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 5 and body["cycle"]["appraisalCount"] == 5
    rows = await appraisals_of(engine, c["id"])
    assert len(rows) == 5 and {a.status for a in rows} == {"pending_self"}
    by_emp = {a.employee_id: a for a in rows}
    assert {report["id"], probation["id"], boss["id"], on_last_day["id"]} <= set(by_emp)
    # manager and department are snapshotted
    assert by_emp[report["id"]].manager_id == boss["id"]
    assert by_emp[report["id"]].department_id == dep["id"]
    # everyone without a manager is flagged for HR
    flagged = {x["id"] for x in body["withoutManager"]}
    assert boss["id"] in flagged and report["id"] not in flagged and probation["id"] not in flagged and len(flagged) == 3
    assert all(set(x) == {"id", "name"} for x in body["withoutManager"])
    assert (await client.get(f"/appraisal-cycles/{c['id']}")).json()["appraisalCount"] == 5


async def test_launch_with_nobody_eligible_changes_nothing(client):
    c = await mk_cycle(client)
    r = await client.post(f"/appraisal-cycles/{c['id']}/launch")
    assert r.status_code == 422 and err(r)["code"] == "no_eligible_employees"
    assert (await client.get(f"/appraisal-cycles/{c['id']}")).json()["status"] == "draft"


# ---- permissions ------------------------------------------------------------------------
async def test_cycle_routes_need_their_permission(client, anon, login, make):
    await make.employee()
    c = await mk_cycle(client)
    calls = [
        ("get", "/appraisal-cycles", None, "appraisals:view"),
        ("get", f"/appraisal-cycles/{c['id']}", None, "appraisals:view"),
        ("post", "/appraisal-cycles", {**CYCLE, "name": "New", "type": "yearly"}, "appraisals:create"),
        ("post", f"/appraisal-cycles/{c['id']}/launch", None, "appraisals:create"),
        ("patch", f"/appraisal-cycles/{c['id']}", {"name": "X"}, "appraisals:edit"),
        ("post", f"/appraisal-cycles/{c['id']}/close", None, "appraisals:edit"),
        ("post", f"/appraisal-cycles/{c['id']}/release", None, "appraisals:edit"),
        ("delete", f"/appraisal-cycles/{c['id']}", None, "appraisals:delete"),
    ]
    assert (await anon.get("/appraisal-cycles")).status_code == 401
    nobody = await as_user(login, client, ["employees:view"], "nobody")
    for method, path, body, needed in calls:
        kw = {"json": body} if body is not None else {}
        r = await getattr(anon, method)(path, headers=nobody, **kw)
        assert r.status_code == 403 and needed in err(r)["message"], (method, path, r.text)
    # each key unlocks exactly its own routes (never a 403 for the owner of the key)
    for key in ("appraisals:view", "appraisals:create", "appraisals:edit", "appraisals:delete"):
        who = await as_user(login, client, [key], key.split(":")[1] + "er")
        for method, path, body, needed in calls:
            kw = {"json": body} if body is not None else {}
            r = await getattr(anon, method)(path, headers=who, **kw)
            assert (r.status_code != 403) == (needed == key), (key, method, path, r.status_code)
