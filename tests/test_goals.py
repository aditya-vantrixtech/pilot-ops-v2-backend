from types import SimpleNamespace

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.appraisal import Appraisal

PW = "Passw0rd!x"
CYCLE = {
    "name": "H1 2026", "type": "half_yearly", "periodStart": "2026-01-01", "periodEnd": "2026-06-30",
    "selfDue": "2026-07-10", "managerDue": "2026-07-20",
}
GOAL = {"kind": "goal", "title": "Ship the thing"}
KPI = {"kind": "kpi", "title": "Close tickets", "targetValue": 50, "unit": "tickets"}


def err(r):
    return r.json()["error"]


# ---- creation ----------------------------------------------------------------------
async def test_goal_shape_and_self_goal_starts_proposed(world):
    g = await world.goal(world.bob, description="  Do it  ", dueDate="2026-12-31", weight=40)
    assert set(g) == {"id", "createdAt", "updatedAt", "employeeId", "employee", "cycleId", "cycle", "kind",
                      "title", "description", "targetValue", "currentValue", "unit", "weight", "dueDate",
                      "status", "progress", "createdBy", "approvedBy", "approvedAt"}
    assert g["id"].startswith("goal_") and g["status"] == "proposed" and g["employeeId"] == world.bob.id
    assert g["employee"]["id"] == world.bob.id and g["cycle"] is None and g["approvedAt"] is None
    assert (g["description"], g["dueDate"], g["weight"], g["progress"], g["currentValue"]) == (
        "Do it", "2026-12-31", 40, 0, 0)


async def test_manager_and_hr_goals_start_approved_others_are_refused(world):
    by_mgr = await world.goal(world.alice, world.bob)
    assert by_mgr["status"] == "approved" and by_mgr["approvedBy"] and by_mgr["approvedAt"]
    by_hr = await world.goal(world.hr, world.carol)
    assert by_hr["status"] == "approved"
    for who, target in ((world.carol, world.bob), (world.bob, world.alice), (world.viewer, world.bob),
                        (world.alice, world.carol)):
        r = await world.call(who, "post", "/goals", json={**GOAL, "employeeId": target.id})
        assert r.status_code == 403 and err(r)["code"] == "forbidden", (who.id, target.id)
    r = await world.call(world.bob, "post", "/goals", json={**GOAL, "employeeId": "emp_nope"})
    assert r.status_code == 422 and "employeeId" in err(r)["fields"]


async def test_account_without_an_employee_cannot_create_for_itself(world):
    r = await world.admin.post("/goals", json=GOAL)  # superadmin has no linked employee
    assert r.status_code == 422 and "employeeId" in err(r)["fields"]
    assert (await world.admin.post("/goals", json={**GOAL, "employeeId": world.bob.id})).status_code == 201


@pytest.mark.parametrize("bad,field", [
    ({"title": "  "}, "title"), ({"kind": "okr"}, "kind"), ({"kind": "kpi", "targetValue": None}, "targetValue"),
    ({"targetValue": 0}, "targetValue"), ({"targetValue": -3}, "targetValue"),
    ({"weight": 101}, "weight"), ({"weight": -1}, "weight"), ({"weight": "10"}, "weight"),
    ({"dueDate": "2026/12/31"}, "dueDate"), ({"description": "d" * 2001}, "description"),
    ({"unit": "u" * 41}, "unit"),
])
async def test_goal_field_validation(world, bad, field):
    r = await world.call(world.bob, "post", "/goals", json={**GOAL, **bad})
    assert r.status_code == 422 and field in err(r)["fields"], r.text


async def test_cycle_link_and_weight_budget(world):
    open_cycle = (await world.admin.post("/appraisal-cycles", json=CYCLE)).json()
    r = await world.call(world.bob, "post", "/goals", json={**GOAL, "cycleId": "apc_nope"})
    assert r.status_code == 422 and "cycleId" in err(r)["fields"]

    a = await world.goal(world.bob, cycleId=open_cycle["id"], weight=60)
    assert a["cycle"] == {"id": open_cycle["id"], "name": "H1 2026"}
    r = await world.call(world.bob, "post", "/goals", json={**GOAL, "cycleId": open_cycle["id"], "weight": 41})
    assert r.status_code == 422 and "60 already used" in err(r)["fields"]["weight"]
    b = await world.goal(world.bob, cycleId=open_cycle["id"], weight=40)
    # other employees and goals outside the cycle have their own budget
    await world.goal(world.carol, cycleId=open_cycle["id"], weight=100)
    await world.goal(world.bob, weight=100)
    # cancelling frees the budget; re-opening needs room again
    assert (await world.call(world.bob, "patch", f"/goals/{b['id']}", json={"status": "cancelled"})).status_code == 200
    c = await world.goal(world.bob, cycleId=open_cycle["id"], weight=40)
    # b is cancelled and c now holds its budget: reopening b has to fit again
    r = await world.call(world.alice, "patch", f"/goals/{b['id']}", json={"status": "in_progress"})
    assert r.status_code == 422 and "weight" in err(r)["fields"]
    assert (await world.call(world.bob, "delete", f"/goals/{c['id']}")).status_code == 204
    r = await world.call(world.alice, "patch", f"/goals/{b['id']}", json={"status": "in_progress"})
    assert r.status_code == 200 and r.json()["status"] == "in_progress"


async def test_cannot_link_goal_to_a_closed_cycle(world, make):
    await make.employee()
    c = (await world.admin.post("/appraisal-cycles", json=CYCLE)).json()
    assert (await world.admin.post(f"/appraisal-cycles/{c['id']}/launch")).status_code == 200
    assert (await world.admin.post(f"/appraisal-cycles/{c['id']}/close")).status_code == 200
    r = await world.call(world.bob, "post", "/goals", json={**GOAL, "cycleId": c["id"]})
    assert r.status_code == 422 and "closed" in err(r)["fields"]["cycleId"]


# ---- visibility -----------------------------------------------------------------------
async def test_who_sees_which_goals(world):
    gb = await world.goal(world.bob, title="bob goal")
    ga = await world.goal(world.alice, title="alice goal")
    gc = await world.goal(world.carol, title="carol goal")

    async def titles(who, path="/goals"):
        r = await world.call(who, "get", path)
        assert r.status_code == 200, r.text
        return sorted(g["title"] for g in r.json()["data"])

    assert await titles(world.bob) == ["bob goal"]
    assert await titles(world.alice) == ["alice goal", "bob goal"]  # self + direct reports
    assert await titles(world.carol) == ["carol goal"]
    assert await titles(world.hr) == ["alice goal", "bob goal", "carol goal"]
    assert await titles(world.viewer) == await titles(world.hr)
    assert await titles(world.hr, f"/goals?employeeId={world.bob.id}") == ["bob goal"]
    assert await titles(world.carol, f"/goals?employeeId={world.bob.id}") == []  # filter can't widen scope

    # a single goal: invisible == not found
    assert (await world.call(world.alice, "get", f"/goals/{gb['id']}")).status_code == 200
    for who, g in ((world.carol, gb), (world.bob, ga), (world.alice, gc)):
        r = await world.call(who, "get", f"/goals/{g['id']}")
        assert r.status_code == 404 and err(r)["code"] == "not_found"

    # per-employee listing follows the same rule
    assert await titles(world.alice, f"/employees/{world.bob.id}/goals") == ["bob goal"]
    assert (await world.call(world.carol, "get", f"/employees/{world.bob.id}/goals")).status_code == 404
    assert (await world.call(world.hr, "get", "/employees/emp_nope/goals")).status_code == 404


async def test_account_without_employee_or_permission_sees_nothing(world, login):
    role = await world.admin.post("/roles", json={"name": "Bare", "permissions": ["employees:view"]})
    await world.admin.post("/users", json={"username": "bare", "name": "Bare", "roleId": role.json()["id"],
                                           "password": PW, "mustChangePassword": False})
    bare = SimpleNamespace(h=await login("bare", PW))
    r = await world.call(bare, "get", "/goals")
    assert r.status_code == 403 and err(r)["code"] == "forbidden"


async def test_list_filters_sort_and_pagination(world):
    await world.goal(world.bob, title="b-kpi", **{k: v for k, v in KPI.items() if k != "title"})
    await world.goal(world.bob, title="a-goal")
    r = await world.call(world.bob, "get", "/goals", params={"kind": "kpi"})
    assert [g["title"] for g in r.json()["data"]] == ["b-kpi"]
    r = await world.call(world.bob, "get", "/goals", params={"sort": "title", "pageSize": 1})
    assert r.json()["meta"]["total"] == 2 and r.json()["data"][0]["title"] == "a-goal"
    assert (await world.call(world.bob, "get", "/goals", params={"status": "approved"})).json()["meta"]["total"] == 0
    assert (await world.call(world.bob, "get", "/goals", params={"search": "KPI"})).json()["meta"]["total"] == 1


# ---- approval -------------------------------------------------------------------------
async def test_approval_rules(world):
    g = await world.goal(world.bob)
    url = f"/goals/{g['id']}/approve"
    for who in (world.bob, world.carol, world.viewer):
        r = await world.call(who, "post", url)
        assert r.status_code in (403, 404), who.id
    assert (await world.call(world.bob, "post", url)).status_code == 403  # never your own
    assert (await world.call(world.carol, "post", url)).status_code == 404  # can't even see it
    assert (await world.call(world.viewer, "post", url)).status_code == 403  # view-only HR

    r = await world.call(world.alice, "post", url)
    assert r.status_code == 200 and r.json()["status"] == "approved" and r.json()["approvedBy"]
    r = await world.call(world.hr, "post", url)
    assert r.status_code == 409 and err(r)["code"] == "invalid_transition"
    # HR can approve, but not their own goal
    mine = await world.goal(world.hr, title="hr own")
    assert (await world.call(world.hr, "post", f"/goals/{mine['id']}/approve")).status_code == 403
    assert (await world.call(world.alice, "post", "/goals/goal_nope/approve")).status_code == 404


# ---- editing --------------------------------------------------------------------------
async def test_employee_edit_rights_depend_on_approval(world):
    g = await world.goal(world.bob)
    url = f"/goals/{g['id']}"
    r = await world.call(world.bob, "patch", url, json={"title": "Better title", "weight": 20, "dueDate": "2026-09-01"})
    assert r.status_code == 200 and r.json()["title"] == "Better title"
    # a proposed goal cannot be started by its owner, but can be withdrawn
    for body in ({"status": "in_progress"}, {"status": "completed"}):
        assert (await world.call(world.bob, "patch", url, json=body)).status_code == 403
    await world.call(world.alice, "post", f"{url}/approve")
    # after approval: only in_progress / completed
    assert (await world.call(world.bob, "patch", url, json={"title": "sneaky"})).status_code == 403
    assert (await world.call(world.bob, "patch", url, json={"status": "cancelled"})).status_code == 403
    assert (await world.call(world.bob, "patch", url, json={"status": "in_progress", "weight": 1})).status_code == 403
    r = await world.call(world.bob, "patch", url, json={"status": "completed"})
    assert r.status_code == 200 and r.json()["status"] == "completed"
    # strangers and view-only HR
    assert (await world.call(world.carol, "patch", url, json={"title": "x"})).status_code == 404
    assert (await world.call(world.viewer, "patch", url, json={"title": "x"})).status_code == 403


async def test_manager_and_hr_edit_everything_nulls_clear_optional_fields(world):
    g = await world.goal(world.bob, description="d", dueDate="2026-09-01", **{k: v for k, v in KPI.items() if k != "title"})
    await world.call(world.alice, "post", f"/goals/{g['id']}/approve")
    url = f"/goals/{g['id']}"
    r = await world.call(world.alice, "patch", url, json={
        "title": "New", "description": None, "dueDate": None, "targetValue": 80, "weight": 10})
    assert r.status_code == 200
    assert (r.json()["description"], r.json()["dueDate"], r.json()["targetValue"]) == (None, None, 80)
    for field in ("title", "kind", "weight", "status"):
        r = await world.call(world.hr, "patch", url, json={field: None})
        assert r.status_code == 422 and field in err(r)["fields"], field
    # a KPI must keep its target; turning it into a plain goal first is fine
    r = await world.call(world.hr, "patch", url, json={"targetValue": None})
    assert r.status_code == 422 and "targetValue" in err(r)["fields"]
    r = await world.call(world.hr, "patch", url, json={"kind": "goal", "targetValue": None})
    assert r.status_code == 200 and r.json()["kind"] == "goal"
    # status is limited to what PATCH can set; approval has its own endpoint
    for bad in ("proposed", "approved", "done"):
        assert (await world.call(world.hr, "patch", url, json={"status": bad})).status_code == 422
    # a proposed goal must be approved before it can be started
    p = await world.goal(world.bob, title="p")
    r = await world.call(world.hr, "patch", f"/goals/{p['id']}", json={"status": "in_progress"})
    assert r.status_code == 409 and err(r)["code"] == "invalid_transition"
    assert (await world.call(world.hr, "patch", f"/goals/{p['id']}", json={"status": "cancelled"})).status_code == 200


# ---- progress -------------------------------------------------------------------------
async def test_progress_logging_for_kpis_and_plain_goals(world):
    kpi = await world.goal(world.alice, world.bob, **KPI)
    url = f"/goals/{kpi['id']}/updates"
    assert kpi["status"] == "approved" and kpi["progress"] == 0

    r = await world.call(world.bob, "post", url, json={"value": 20, "note": "  week 1  "})
    assert r.status_code == 201, r.text
    assert (r.json()["value"], r.json()["progress"], r.json()["note"]) == (20, 40, "week 1")
    assert r.json()["createdBy"]["id"] and set(r.json()) == {"id", "goalId", "value", "progress", "note", "createdBy", "createdAt"}
    got = (await world.call(world.bob, "get", f"/goals/{kpi['id']}")).json()
    assert (got["status"], got["currentValue"], got["progress"]) == ("in_progress", 20, 40)
    r = await world.call(world.alice, "post", url, json={"value": 75})  # manager may log too; caps at 100
    assert r.json()["progress"] == 100
    assert (await world.call(world.bob, "get", f"/goals/{kpi['id']}")).json()["progress"] == 100

    log = (await world.call(world.bob, "get", url)).json()
    assert log["meta"]["total"] == 2 and [e["value"] for e in log["data"]] == [75, 20]  # newest first
    # progress on a goal with a target comes from value, never typed in
    r = await world.call(world.bob, "post", url, json={"progress": 10})
    assert r.status_code == 422 and "progress" in err(r)["fields"]

    plain = await world.goal(world.alice, world.bob, title="plain")
    purl = f"/goals/{plain['id']}/updates"
    r = await world.call(world.bob, "post", purl, json={"value": 3})
    assert r.status_code == 422 and "value" in err(r)["fields"]
    r = await world.call(world.bob, "post", purl, json={"progress": 55})
    assert r.status_code == 201 and r.json()["progress"] == 55
    assert (await world.call(world.bob, "get", f"/goals/{plain['id']}")).json()["progress"] == 55
    for bad in ({}, {"progress": 101}, {"progress": -1}, {"progress": 5.5}, {"value": -1}):
        r = await world.call(world.bob, "post", purl, json=bad)
        assert r.status_code == 422, bad
    assert (await world.call(world.bob, "post", purl, json={"note": "just a note"})).status_code == 201


async def test_progress_rules_by_status_and_person(world):
    proposed = await world.goal(world.bob)
    r = await world.call(world.bob, "post", f"/goals/{proposed['id']}/updates", json={"progress": 5})
    assert r.status_code == 409 and err(r)["code"] == "invalid_transition"
    done = await world.goal(world.alice, world.bob, title="done")
    await world.call(world.bob, "patch", f"/goals/{done['id']}", json={"status": "completed"})
    assert (await world.call(world.bob, "post", f"/goals/{done['id']}/updates", json={"progress": 5})).status_code == 409
    ok = await world.goal(world.alice, world.bob, title="ok")
    for who, code in ((world.carol, 404), (world.viewer, 403)):
        r = await world.call(who, "post", f"/goals/{ok['id']}/updates", json={"progress": 5})
        assert r.status_code == code, who.id
    assert (await world.call(world.carol, "get", f"/goals/{ok['id']}/updates")).status_code == 404


# ---- locking --------------------------------------------------------------------------
async def test_goals_lock_when_the_cycle_closes(world, make):
    await make.employee()
    c = (await world.admin.post("/appraisal-cycles", json=CYCLE)).json()
    g = await world.goal(world.alice, world.bob, cycleId=c["id"], weight=50)
    await world.admin.post(f"/appraisal-cycles/{c['id']}/launch")
    await world.admin.post(f"/appraisal-cycles/{c['id']}/close")
    for method, path, body in (("patch", f"/goals/{g['id']}", {"title": "late"}),
                               ("post", f"/goals/{g['id']}/updates", {"progress": 9}),
                               ("delete", f"/goals/{g['id']}", None)):
        kw = {"json": body} if body else {}
        r = await world.call(world.alice, method, path, **kw)
        assert r.status_code == 409 and err(r)["code"] == "goal_locked", (method, r.text)
    assert (await world.call(world.bob, "get", f"/goals/{g['id']}")).status_code == 200  # still readable


async def test_goals_lock_after_manager_sign_off(world, engine, make):
    await make.employee()
    c = (await world.admin.post("/appraisal-cycles", json=CYCLE)).json()
    g = await world.goal(world.alice, world.bob, cycleId=c["id"])
    await world.admin.post(f"/appraisal-cycles/{c['id']}/launch")
    assert (await world.call(world.alice, "patch", f"/goals/{g['id']}", json={"title": "still ok"})).status_code == 200

    async def set_status(status):
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            await db.execute(update(Appraisal).where(Appraisal.employee_id == world.bob.id).values(status=status))
            await db.commit()

    await set_status("self_submitted")
    assert (await world.call(world.alice, "patch", f"/goals/{g['id']}", json={"title": "ok too"})).status_code == 200
    for status in ("manager_submitted", "finalized"):
        await set_status(status)
        r = await world.call(world.alice, "patch", f"/goals/{g['id']}", json={"title": "locked"})
        assert r.status_code == 409 and err(r)["code"] == "goal_locked", status
    # other employees' goals in the same cycle are unaffected
    other = await world.goal(world.hr, world.carol, cycleId=c["id"])
    assert (await world.call(world.hr, "patch", f"/goals/{other['id']}", json={"title": "fine"})).status_code == 200


# ---- delete ---------------------------------------------------------------------------
async def test_delete_rules(world):
    mine = await world.goal(world.bob, title="proposed")
    assert (await world.call(world.carol, "delete", f"/goals/{mine['id']}")).status_code == 404
    assert (await world.call(world.viewer, "delete", f"/goals/{mine['id']}")).status_code == 403
    assert (await world.call(world.bob, "delete", f"/goals/{mine['id']}")).status_code == 204  # withdraw
    assert (await world.call(world.bob, "get", f"/goals/{mine['id']}")).status_code == 404

    approved = await world.goal(world.alice, world.bob, title="approved")
    assert (await world.call(world.bob, "delete", f"/goals/{approved['id']}")).status_code == 403
    assert (await world.call(world.alice, "delete", f"/goals/{approved['id']}")).status_code == 204
    other = await world.goal(world.hr, world.carol, title="hr")
    assert (await world.call(world.hr, "delete", f"/goals/{other['id']}")).status_code == 204
    assert (await world.call(world.hr, "delete", f"/goals/{other['id']}")).status_code == 404


async def test_deleting_a_draft_cycle_keeps_and_unlinks_its_goals(world):
    c = (await world.admin.post("/appraisal-cycles", json=CYCLE)).json()
    g = await world.goal(world.bob, cycleId=c["id"])
    assert (await world.admin.delete(f"/appraisal-cycles/{c['id']}")).status_code == 204
    got = (await world.call(world.bob, "get", f"/goals/{g['id']}")).json()
    assert got["cycleId"] is None and got["cycle"] is None


# ---- principal / catalog --------------------------------------------------------------
async def test_me_does_not_leak_the_internal_employee_id(world, login):
    r = await world.call(world.bob, "get", "/me")
    assert set(r.json()) == {"id", "username", "name", "role", "permissions", "mustChangePassword", "employeeId"}


async def test_appraisals_module_in_permission_catalog(client):
    groups = {g["module"]: g for g in (await client.get("/permissions")).json()}
    assert [p["key"] for p in groups["appraisals"]["permissions"]] == [
        "appraisals:view", "appraisals:create", "appraisals:edit", "appraisals:delete"]
