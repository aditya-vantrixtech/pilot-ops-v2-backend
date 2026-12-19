from datetime import UTC, datetime, timedelta
from types import SimpleNamespace


def err(r):
    return r.json()["error"]


def future(days: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=days)).isoformat()


async def start(world, self_due=None, manager_due=None, bob_goals=True):
    """A launched cycle. bob has two approved goals (weights 60/40) plus a proposed and a cancelled
    one that must not be scored; everyone else has no goals. Returns (cycle, {employeeId: appraisalId})."""
    r = await world.admin.post("/appraisal-cycles", json={
        "name": "H1 2026", "type": "half_yearly", "periodStart": "2026-01-01", "periodEnd": "2026-06-30",
        "selfDue": self_due or future(30), "managerDue": manager_due or future(60)})
    assert r.status_code == 201, r.text
    cycle = r.json()
    if bob_goals:
        await world.goal(world.alice, world.bob, title="Ship v2", cycleId=cycle["id"], weight=60)
        await world.goal(world.alice, world.bob, title="Mentor juniors", cycleId=cycle["id"], weight=40)
        await world.goal(world.bob, title="Proposed only", cycleId=cycle["id"])  # never approved
        gone = await world.goal(world.alice, world.bob, title="Cancelled", cycleId=cycle["id"])
        await world.call(world.alice, "patch", f"/goals/{gone['id']}", json={"status": "cancelled"})
    r = await world.admin.post(f"/appraisal-cycles/{cycle['id']}/launch")
    assert r.status_code == 200, r.text
    r = await world.admin.get("/appraisals", params={"cycleId": cycle["id"], "pageSize": 200})
    return cycle, {a["employeeId"]: a["id"] for a in r.json()["data"]}


async def detail(world, who, appraisal_id):
    r = await world.call(who, "get", f"/appraisals/{appraisal_id}")
    assert r.status_code == 200, r.text
    return r.json()


def scores(d, side, values):
    pairs = zip(d["items"], values, strict=False)  # `values` may cover only the first items
    return [{"id": i["id"], "score": v, "comment": f"{side} note {n}"} for n, (i, v) in enumerate(pairs)]


async def self_submit(world, aid, values=(4, 3), summary="Good half"):
    d = await detail(world, world.bob, aid)
    r = await world.call(world.bob, "put", f"/appraisals/{aid}/self", json={"summary": summary, "items": scores(d, "self", values)})
    assert r.status_code == 200, r.text
    r = await world.call(world.bob, "post", f"/appraisals/{aid}/self/submit")
    assert r.status_code == 200, r.text
    return r.json()


async def manager_submit(world, who, aid, values=(4, 5), summary="Strong", **extra):
    d = await detail(world, who, aid)
    r = await world.call(who, "put", f"/appraisals/{aid}/manager",
                         json={"summary": summary, "items": scores(d, "mgr", values), **extra})
    assert r.status_code == 200, r.text
    return await world.call(who, "post", f"/appraisals/{aid}/manager/submit")


# ---- items --------------------------------------------------------------------------------
async def test_items_come_from_the_employees_scorable_goals(world):
    _, ids = await start(world)
    d = await detail(world, world.bob, ids[world.bob.id])
    assert [(i["title"], i["weight"]) for i in d["items"]] == [("Ship v2", 60), ("Mentor juniors", 40)]
    assert all(i["goalId"] and i["selfScore"] is None for i in d["items"])
    # no goals -> one general item so there is still something to rate
    c = await detail(world, world.carol, ids[world.carol.id])
    assert [(i["title"], i["weight"], i["goalId"]) for i in c["items"]] == [("Overall performance", 100, None)]


async def test_items_follow_goal_changes_until_the_employee_submits(world):
    cycle, ids = await start(world)
    bob, carol = ids[world.bob.id], ids[world.carol.id]
    await detail(world, world.bob, bob)
    # edit, add and cancel goals after launch
    first = (await detail(world, world.bob, bob))["items"][0]
    await world.call(world.alice, "patch", f"/goals/{first['goalId']}", json={"title": "Ship v2.1", "weight": 50})
    await world.goal(world.hr, world.bob, title="Late goal", cycleId=cycle["id"], weight=10)
    d = await detail(world, world.bob, bob)
    assert [(i["title"], i["weight"]) for i in d["items"]] == [
        ("Ship v2.1", 50), ("Mentor juniors", 40), ("Late goal", 10)]
    assert d["items"][0]["id"] == first["id"]  # same item, scores would survive
    # general item is replaced once the employee gets a goal
    await world.goal(world.hr, world.carol, title="Carol goal", cycleId=cycle["id"], weight=100)
    assert [i["title"] for i in (await detail(world, world.carol, carol))["items"]] == ["Carol goal"]
    # after submitting, items are frozen
    await self_submit(world, bob, (3, 3, 3))
    await world.goal(world.hr, world.bob, title="Too late", cycleId=cycle["id"])
    assert len((await detail(world, world.bob, bob))["items"]) == 3


# ---- phase 3: self-assessment ------------------------------------------------------------------
async def test_appraisal_detail_shape_and_actions(world):
    cycle, ids = await start(world)
    d = await detail(world, world.bob, ids[world.bob.id])
    assert set(d) == {
        "id", "createdAt", "updatedAt", "cycleId", "cycle", "employeeId", "employee", "managerId", "manager",
        "department", "status", "selfSubmittedAt", "managerSubmittedAt", "finalizedAt", "overallRating",
        "ratingLabel", "selfSummary", "managerSummary", "computedRating", "overrideRating", "overrideReason",
        "items", "actions"}
    assert d["id"].startswith("apr_") and d["status"] == "pending_self"
    assert d["cycle"]["id"] == cycle["id"] and d["employee"]["id"] == world.bob.id
    assert d["manager"]["id"] == world.alice.id and d["department"]["name"] == "Eng"
    assert d["actions"] == {"editSelf": True, "submitSelf": True, "editManager": False,
                            "submitManager": False, "finalize": False, "reopen": False}


async def test_save_self_assessment_is_partial_and_validated(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    url = f"/appraisals/{aid}/self"
    d = await detail(world, world.bob, aid)
    a, b = d["items"]

    r = await world.call(world.bob, "put", url, json={"summary": "  Draft  "})
    assert r.status_code == 200 and r.json()["selfSummary"] == "Draft"
    r = await world.call(world.bob, "put", url, json={"items": [{"id": a["id"], "score": 4, "comment": "ok"}]})
    got = {i["id"]: i for i in r.json()["items"]}
    assert (got[a["id"]]["selfScore"], got[a["id"]]["selfComment"], got[b["id"]]["selfScore"]) == (4, "ok", None)
    assert r.json()["selfSummary"] == "Draft"  # untouched
    r = await world.call(world.bob, "put", url, json={"items": [{"id": a["id"], "score": None}]})
    got = {i["id"]: i for i in r.json()["items"]}
    assert got[a["id"]]["selfScore"] is None and got[a["id"]]["selfComment"] == "ok"  # only the score cleared
    r = await world.call(world.bob, "put", url, json={"summary": None})
    assert r.json()["selfSummary"] is None

    for bad in ([{"id": "api_nope", "score": 3}], [{"id": a["id"]}, {"id": a["id"]}]):
        r = await world.call(world.bob, "put", url, json={"items": bad})
        assert r.status_code == 422 and "items" in err(r)["fields"]
    for score in (0, 6, "3", 3.5, True):
        r = await world.call(world.bob, "put", url, json={"items": [{"id": a["id"], "score": score}]})
        assert r.status_code == 422, score
    r = await world.call(world.bob, "put", url, json={"summary": "s" * 4001})
    assert r.status_code == 422 and "summary" in err(r)["fields"]


async def test_submit_needs_summary_and_every_score_then_is_idempotent(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    submit = f"/appraisals/{aid}/self/submit"
    r = await world.call(world.bob, "post", submit)
    assert r.status_code == 422 and set(err(r)["fields"]) == {"summary", "items"}
    assert "2 item(s)" in err(r)["fields"]["items"]
    d = await detail(world, world.bob, aid)
    await world.call(world.bob, "put", f"/appraisals/{aid}/self", json={"items": scores(d, "self", (4, None))})
    r = await world.call(world.bob, "post", submit)
    assert "1 item(s)" in err(r)["fields"]["items"]

    done = await self_submit(world, aid, (4, 3))
    assert done["status"] == "self_submitted" and done["selfSubmittedAt"]
    assert done["actions"]["editSelf"] is False
    again = await world.call(world.bob, "post", submit)  # double click / retry
    assert again.status_code == 200 and again.json()["selfSubmittedAt"] == done["selfSubmittedAt"]
    r = await world.call(world.bob, "put", f"/appraisals/{aid}/self", json={"summary": "changed my mind"})
    assert r.status_code == 409 and err(r)["code"] == "invalid_transition"


async def test_only_the_employee_writes_their_self_assessment(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    for who, code in ((world.alice, 403), (world.hr, 403), (world.viewer, 403), (world.carol, 404)):
        for method, path, body in (("put", f"/appraisals/{aid}/self", {"summary": "x"}),
                                   ("post", f"/appraisals/{aid}/self/submit", None)):
            kw = {"json": body} if body else {}
            r = await world.call(who, method, path, **kw)
            assert r.status_code == code, (who.id, method, r.text)


async def test_self_assessment_deadline_and_cycle_state(world):
    cycle, ids = await start(world, self_due="2026-07-10", manager_due="2026-07-20")  # long past
    aid = ids[world.bob.id]
    r = await world.call(world.bob, "put", f"/appraisals/{aid}/self", json={"summary": "late"})
    assert r.status_code == 409 and err(r)["code"] == "deadline_passed" and "2026-07-10" in err(r)["message"]
    assert (await detail(world, world.bob, aid))["actions"]["editSelf"] is False
    # HR extends the deadline on the cycle
    r = await world.admin.patch(f"/appraisal-cycles/{cycle['id']}", json={"selfDue": future(5), "managerDue": future(9)})
    assert r.status_code == 200
    assert (await world.call(world.bob, "put", f"/appraisals/{aid}/self", json={"summary": "on time"})).status_code == 200
    # a closed cycle takes no more writes
    await world.admin.post(f"/appraisal-cycles/{cycle['id']}/close")
    r = await world.call(world.bob, "put", f"/appraisals/{aid}/self", json={"summary": "x"})
    assert r.status_code == 409 and err(r)["code"] == "cycle_not_open"


# ---- visibility ------------------------------------------------------------------------------------
async def test_manager_sees_the_self_assessment_only_after_it_is_submitted(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    d = await detail(world, world.bob, aid)
    await world.call(world.bob, "put", f"/appraisals/{aid}/self",
                     json={"summary": "private draft", "items": scores(d, "self", (5, 5))})
    seen = await detail(world, world.alice, aid)
    assert seen["selfSummary"] is None and all(i["selfScore"] is None for i in seen["items"])
    assert (await detail(world, world.viewer, aid))["selfSummary"] == "private draft"  # HR sees drafts
    await world.call(world.bob, "post", f"/appraisals/{aid}/self/submit")
    seen = await detail(world, world.alice, aid)
    assert seen["selfSummary"] == "private draft" and [i["selfScore"] for i in seen["items"]] == [5, 5]
    for who in (world.carol,):
        assert (await world.call(who, "get", f"/appraisals/{aid}")).status_code == 404
    assert (await world.call(world.bob, "get", "/appraisals/apr_nope")).status_code == 404


# ---- phase 4 + 5: manager evaluation and rating -------------------------------------------------------
async def test_manager_waits_for_the_self_assessment_unless_hr_waives_it(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    r = await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"summary": "early"})
    assert r.status_code == 409 and "self-assessment" in err(r)["message"]
    assert (await world.call(world.hr, "put", f"/appraisals/{aid}/manager", json={"summary": "waived"})).status_code == 200
    await self_submit(world, aid)
    assert (await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"summary": "ok"})).status_code == 200


async def test_who_may_evaluate(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    await self_submit(world, aid)
    for who, code in ((world.bob, 403), (world.viewer, 403), (world.carol, 404)):
        r = await world.call(who, "put", f"/appraisals/{aid}/manager", json={"summary": "x"})
        assert r.status_code == code, who.id
        r = await world.call(who, "post", f"/appraisals/{aid}/manager/submit")
        assert r.status_code == code, who.id
    assert (await detail(world, world.alice, aid))["actions"]["editManager"] is True
    assert (await detail(world, world.bob, aid))["actions"]["editManager"] is False


async def test_rating_is_the_weighted_average_of_the_managers_scores(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    await self_submit(world, aid)
    d = await detail(world, world.alice, aid)
    await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"items": scores(d, "mgr", (4, 5))})
    # the draft already shows the preview; nothing is stored yet
    pre = await detail(world, world.alice, aid)
    assert pre["computedRating"] == 4.4 and pre["overallRating"] is None
    r = await world.call(world.alice, "post", f"/appraisals/{aid}/manager/submit")
    assert r.status_code == 422 and set(err(r)["fields"]) == {"summary"}
    await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"summary": "Strong half"})

    r = await world.call(world.alice, "post", f"/appraisals/{aid}/manager/submit")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "manager_submitted" and d["managerSubmittedAt"]
    assert (d["computedRating"], d["overallRating"], d["ratingLabel"]) == (4.4, 4.4, "Exceeds Expectations")
    assert d["overrideRating"] is None and d["managerSummary"] == "Strong half"
    assert [(i["managerScore"], i["managerComment"]) for i in d["items"]] == [(4, "mgr note 0"), (5, "mgr note 1")]
    # idempotent, then locked
    again = await world.call(world.alice, "post", f"/appraisals/{aid}/manager/submit")
    assert again.status_code == 200 and again.json()["managerSubmittedAt"] == d["managerSubmittedAt"]
    r = await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"summary": "edit"})
    assert r.status_code == 409 and err(r)["code"] == "invalid_transition"


async def test_manager_submit_lists_whats_missing(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    await self_submit(world, aid)
    r = await world.call(world.alice, "post", f"/appraisals/{aid}/manager/submit")
    assert r.status_code == 422 and set(err(r)["fields"]) == {"summary", "items"}
    d = await detail(world, world.alice, aid)
    await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={
        "summary": "s", "items": scores(d, "m", (3, 3)), "overrideRating": 4.0})
    r = await world.call(world.alice, "post", f"/appraisals/{aid}/manager/submit")
    assert r.status_code == 422 and set(err(r)["fields"]) == {"overrideReason"}
    await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"overrideRating": None, "overrideReason": "because"})
    r = await world.call(world.alice, "post", f"/appraisals/{aid}/manager/submit")
    assert set(err(r)["fields"]) == {"overrideRating"}
    for bad in (0.9, 5.1, "x"):
        r = await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"overrideRating": bad})
        assert r.status_code == 422 and "overrideRating" in err(r)["fields"], bad


async def test_override_replaces_the_computed_rating_but_keeps_it(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    await self_submit(world, aid)
    r = await manager_submit(world, world.alice, aid, values=(4, 5), overrideRating=3.46,
                             overrideReason="  Missed the Q2 launch  ")
    d = r.json()
    assert r.status_code == 200, r.text
    assert (d["computedRating"], d["overrideRating"], d["overallRating"]) == (4.4, 3.5, 3.5)
    assert d["ratingLabel"] == "Exceeds Expectations" and d["overrideReason"] == "Missed the Q2 launch"


async def test_equal_weights_when_goals_have_none_and_general_item_fallback(world):
    _, ids = await start(world, bob_goals=False)
    aid = ids[world.carol.id]
    d = await detail(world, world.hr, aid)
    assert [(i["title"], i["weight"]) for i in d["items"]] == [("Overall performance", 100)]
    r = await manager_submit(world, world.hr, aid, values=(2,))  # HR waives self + acts for the manager
    assert r.status_code == 200 and r.json()["overallRating"] == 2.0
    assert r.json()["ratingLabel"] == "Below Expectations"


async def test_manager_deadline_binds_the_manager_not_hr(world):
    cycle, ids = await start(world)
    aid = ids[world.bob.id]
    await self_submit(world, aid)
    # move both deadlines into the past: allowed while open (period/type are what's frozen)
    r = await world.admin.patch(f"/appraisal-cycles/{cycle['id']}", json={"selfDue": "2026-07-10", "managerDue": "2026-07-20"})
    assert r.status_code == 200
    r = await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"summary": "late"})
    assert r.status_code == 409 and err(r)["code"] == "deadline_passed"
    assert (await world.call(world.hr, "put", f"/appraisals/{aid}/manager", json={"summary": "hr"})).status_code == 200


# ---- finalize / reopen / release ------------------------------------------------------------------------
async def test_finalize_is_hr_only_and_needs_the_manager_to_have_submitted(world):
    cycle, ids = await start(world)
    aid = ids[world.bob.id]
    url = f"/appraisals/{aid}/finalize"
    await self_submit(world, aid)
    r = await world.call(world.hr, "post", url)
    assert r.status_code == 409 and err(r)["code"] == "invalid_transition"
    await manager_submit(world, world.alice, aid)
    for who, code in ((world.alice, 403), (world.bob, 403), (world.viewer, 403), (world.carol, 404)):
        assert (await world.call(who, "post", url)).status_code == code, who.id
    r = await world.call(world.hr, "post", url)
    assert r.status_code == 200 and r.json()["status"] == "finalized" and r.json()["finalizedAt"]
    assert (await world.call(world.hr, "post", url)).status_code == 409
    # locked for good
    assert (await world.call(world.hr, "post", f"/appraisals/{aid}/reopen")).status_code == 409
    r = await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"summary": "x"})
    assert r.status_code == 409
    # a closed cycle can still be finalized, a released one cannot
    cid = cycle["id"]
    other = ids[world.carol.id]
    await manager_submit(world, world.hr, other, values=(3,))
    await world.admin.post(f"/appraisal-cycles/{cid}/close")
    assert (await world.call(world.hr, "post", f"/appraisals/{other}/finalize")).status_code == 200
    await world.admin.post(f"/appraisal-cycles/{cid}/release", params={"force": True})
    r = await world.call(world.hr, "post", f"/appraisals/{ids[world.alice.id]}/finalize")
    assert r.status_code == 409 and err(r)["code"] == "cycle_not_open"


async def test_reopen_steps_back_one_stage(world):
    cycle, ids = await start(world)
    aid = ids[world.bob.id]
    url = f"/appraisals/{aid}/reopen"
    assert (await world.call(world.hr, "post", url)).status_code == 409  # nothing submitted yet
    await self_submit(world, aid)
    await manager_submit(world, world.alice, aid, overrideRating=3.0, overrideReason="calibrated")
    for who, code in ((world.alice, 403), (world.bob, 403), (world.carol, 404)):
        assert (await world.call(who, "post", url)).status_code == code

    r = await world.call(world.hr, "post", url)  # manager_submitted -> self_submitted
    d = r.json()
    assert r.status_code == 200 and d["status"] == "self_submitted" and d["managerSubmittedAt"] is None
    assert (d["computedRating"], d["overallRating"]) == (4.4, None)  # stored result cleared; preview remains
    assert [i["managerScore"] for i in d["items"]] == [4, 5] and d["overrideRating"] == 3.0  # draft kept
    assert d["actions"]["editManager"] is True  # HR may act for the manager
    assert (await world.call(world.alice, "put", f"/appraisals/{aid}/manager", json={"summary": "revised"})).status_code == 200
    assert (await world.call(world.alice, "post", f"/appraisals/{aid}/manager/submit")).status_code == 200

    await world.call(world.hr, "post", url)
    r = await world.call(world.hr, "post", url)  # self_submitted -> pending_self
    assert r.status_code == 200 and r.json()["status"] == "pending_self" and r.json()["selfSubmittedAt"] is None
    assert (await world.call(world.bob, "put", f"/appraisals/{aid}/self", json={"summary": "corrected"})).status_code == 200

    await world.admin.post(f"/appraisal-cycles/{cycle['id']}/close")
    assert (await world.call(world.hr, "post", url)).status_code == 409  # cycle no longer open


async def test_employee_sees_the_result_only_after_finalize_and_release(world):
    cycle, ids = await start(world)
    aid, cid = ids[world.bob.id], cycle["id"]
    await self_submit(world, aid)
    await manager_submit(world, world.alice, aid, overrideRating=4.0, overrideReason="calibrated")

    def hidden(d):
        return (d["overallRating"], d["ratingLabel"], d["managerSummary"], d["computedRating"],
                d["overrideRating"], d["overrideReason"]) == (None,) * 6 and all(
            i["managerScore"] is None and i["managerComment"] is None for i in d["items"])

    assert hidden(await detail(world, world.bob, aid))            # manager submitted
    await world.call(world.hr, "post", f"/appraisals/{aid}/finalize")
    assert hidden(await detail(world, world.bob, aid))            # finalized, cycle not released
    assert (await world.call(world.bob, "get", "/appraisals/me")).json()["data"][0]["overallRating"] is None
    await world.admin.post(f"/appraisal-cycles/{cid}/close")
    assert hidden(await detail(world, world.bob, aid))            # closed, still not released
    await world.admin.post(f"/appraisal-cycles/{cid}/release", params={"force": True})

    d = await detail(world, world.bob, aid)
    assert (d["overallRating"], d["ratingLabel"], d["managerSummary"]) == (4.0, "Exceeds Expectations", "Strong")
    assert [(i["managerScore"], i["managerComment"]) for i in d["items"]] == [(4, "mgr note 0"), (5, "mgr note 1")]
    # the manager's calibration notes never reach the employee
    assert (d["computedRating"], d["overrideRating"], d["overrideReason"]) == (None, None, None)
    mine = (await world.call(world.bob, "get", "/appraisals/me")).json()["data"][0]
    assert (mine["overallRating"], mine["ratingLabel"]) == (4.0, "Exceeds Expectations")
    # managers and HR always saw the full picture
    full = await detail(world, world.alice, aid)
    assert (full["computedRating"], full["overrideRating"], full["overrideReason"]) == (4.4, 4.0, "calibrated")
    # an appraisal that was never finalized stays hidden even in a released cycle
    carol = await detail(world, world.carol, ids[world.carol.id])
    assert carol["overallRating"] is None and carol["status"] == "pending_self"


async def test_hr_viewing_their_own_appraisal_gets_no_special_view(world):
    _, ids = await start(world)
    aid = ids[world.hr.id]
    r = await world.call(world.hr, "put", f"/appraisals/{aid}/manager", json={"summary": "x"})
    assert r.status_code == 403  # nobody evaluates themselves
    d = await detail(world, world.hr, aid)
    assert (d["computedRating"], d["actions"]["editManager"], d["actions"]["finalize"]) == (None, False, False)
    assert d["actions"]["editSelf"] is True


async def test_release_requires_every_appraisal_finalized_unless_forced(world):
    cycle, ids = await start(world, bob_goals=False)
    cid = cycle["id"]
    # the superadmin (no employee record) completes every appraisal, including HR's own, on the
    # managers' behalf; nobody may evaluate or finalize their own
    root = SimpleNamespace(h={"Authorization": world.admin.headers["Authorization"]})
    for emp_id, aid in ids.items():
        assert (await manager_submit(world, root, aid, values=(3,))).status_code == 200, emp_id
    await world.admin.post(f"/appraisal-cycles/{cid}/close")
    r = await world.admin.post(f"/appraisal-cycles/{cid}/release")
    assert r.status_code == 409 and err(r)["code"] == "appraisals_pending"
    assert f"{len(ids)} of {len(ids)}" in err(r)["message"]
    assert (await world.call(world.hr, "post", f"/appraisals/{ids[world.hr.id]}/finalize")).status_code == 403
    for aid in ids.values():
        assert (await world.call(root, "post", f"/appraisals/{aid}/finalize")).status_code == 200
    r = await world.admin.post(f"/appraisal-cycles/{cid}/release")
    assert r.status_code == 200 and r.json()["status"] == "released"


# ---- lists ---------------------------------------------------------------------------------------------
async def test_my_team_and_hr_lists(world):
    cycle, ids = await start(world)
    r = await world.call(world.bob, "get", "/appraisals/me")
    assert r.status_code == 200 and r.json()["meta"]["total"] == 1
    row = r.json()["data"][0]
    assert row["id"] == ids[world.bob.id] and "items" not in row and row["cycle"]["id"] == cycle["id"]
    assert row["employee"]["id"] == world.bob.id and row["manager"]["id"] == world.alice.id

    team = (await world.call(world.alice, "get", "/appraisals/team")).json()
    assert [a["employeeId"] for a in team["data"]] == [world.bob.id]  # alice's own has no manager
    assert (await world.call(world.alice, "get", "/appraisals/team", params={"status": "finalized"})).json()["meta"]["total"] == 0
    assert (await world.call(world.carol, "get", "/appraisals/team")).json()["meta"]["total"] == 0

    r = await world.call(world.hr, "get", "/appraisals", params={"pageSize": 200})
    assert r.status_code == 200 and r.json()["meta"]["total"] == len(ids)
    for params, expected in (({"employeeId": world.bob.id}, 1), ({"managerId": world.alice.id}, 1),
                             ({"status": "pending_self"}, len(ids)), ({"status": "finalized"}, 0),
                             ({"cycleId": "apc_nope"}, 0)):
        r = await world.call(world.hr, "get", "/appraisals", params=params)
        assert r.json()["meta"]["total"] == expected, params
    assert (await world.call(world.hr, "get", "/appraisals", params={"status": "bogus"})).status_code == 422
    for who in (world.bob, world.alice, world.carol):
        assert (await world.call(who, "get", "/appraisals")).status_code == 403


async def test_account_without_an_employee_has_no_personal_appraisals(world):
    for path in ("/appraisals/me", "/appraisals/team"):
        r = await world.admin.get(path)
        assert r.status_code == 403 and err(r)["code"] == "forbidden", path


async def test_hr_list_shows_ratings_but_employee_list_hides_them(world):
    _, ids = await start(world)
    aid = ids[world.bob.id]
    await self_submit(world, aid)
    await manager_submit(world, world.alice, aid)
    hr_row = (await world.call(world.hr, "get", "/appraisals", params={"employeeId": world.bob.id})).json()["data"][0]
    assert (hr_row["overallRating"], hr_row["ratingLabel"], hr_row["status"]) == (4.4, "Exceeds Expectations", "manager_submitted")
    own = (await world.call(world.bob, "get", "/appraisals/me")).json()["data"][0]
    assert (own["overallRating"], own["ratingLabel"]) == (None, None)
    assert own["status"] == "manager_submitted"
