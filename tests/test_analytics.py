from datetime import UTC, date, datetime, timedelta

PW = "Passw0rd!x"


def at(days):
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


async def mk_client(client, name):
    r = await client.post("/clients", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


async def mk_job(client, client_id, dept_id, title, vacancies=1, status="Open"):
    r = await client.post("/jobs", json={"title": title, "clientId": client_id, "departmentId": dept_id,
                                         "vacancies": vacancies, "status": status})
    assert r.status_code == 201, r.text
    return r.json()


async def mk_cand(client, job_id, recruiter_id, first, status="Applied", **kw):
    r = await client.post("/candidates", json={"firstName": first, "lastName": "T", "email": f"{first}@x.com",
                                               "jobId": job_id, "recruiterId": recruiter_id,
                                               "status": status, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def world(client, make):
    """Two clients; Acme has 2 jobs (Backend x2 positions, Frontend x1), Globex has 1 job."""
    dep = await make.department("Eng")
    rec = await make.employee(dep=dep)
    acme, globex = await mk_client(client, "Acme"), await mk_client(client, "Globex")
    be = await mk_job(client, acme["id"], dep["id"], "Backend Engineer", 2)
    fe = await mk_job(client, acme["id"], dep["id"], "Frontend Engineer", 1)
    ops = await mk_job(client, globex["id"], dep["id"], "DevOps", 3, status="On Hold")
    c = {
        "a": await mk_cand(client, be["id"], rec["id"], "Alice", "Applied", source="LinkedIn"),
        "b": await mk_cand(client, be["id"], rec["id"], "Bob", "Screening"),
        "c": await mk_cand(client, be["id"], rec["id"], "Carl", "Technical Round"),
        "d": await mk_cand(client, fe["id"], rec["id"], "Dina", "Manager Round"),
        "e": await mk_cand(client, fe["id"], rec["id"], "Eve", "Joined"),
        "f": await mk_cand(client, fe["id"], rec["id"], "Finn", "Rejected"),
        "g": await mk_cand(client, ops["id"], rec["id"], "Gus", "Offer Released"),
    }
    return {"rec": rec, "dep": dep, "acme": acme, "globex": globex, "be": be, "fe": fe, "ops": ops, "c": c}


# ---- client report ---------------------------------------------------------------------
async def test_client_report_all_requirements(client, make):
    w = await world(client, make)
    r = await client.get("/analytics/client-report", params={"clientId": w["acme"]["id"], "sort": "firstName"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"client", "job", "summary", "data", "meta"}
    assert b["client"] == {"id": w["acme"]["id"], "name": "Acme"} and b["job"] is None
    assert b["meta"] == {"total": 6, "page": 1, "pageSize": 20}
    assert [x["candidateName"] for x in b["data"]] == ["Alice T", "Bob T", "Carl T", "Dina T", "Eve T", "Finn T"]
    assert {x["position"] for x in b["data"]} == {"Backend Engineer", "Frontend Engineer"}
    assert b["summary"]["total"] == 6
    phases = {p["phase"]: p["count"] for p in b["summary"]["byPhase"]}
    assert list(phases) == ["applied", "shortlisted", "l1", "l2", "l3", "selected", "joined", "rejected"]
    assert phases == {"applied": 1, "shortlisted": 1, "l1": 1, "l2": 1, "l3": 0, "selected": 0, "joined": 1, "rejected": 1}
    row = b["data"][2]
    assert set(row) == {"candidateId", "candidateName", "jobId", "position", "phase", "phaseLabel", "status",
                        "interviewScheduled", "recruiter", "source", "appliedAt"}
    assert (row["phase"], row["phaseLabel"], row["status"]) == ("l1", "L1 (Technical)", "Technical Round")
    assert row["recruiter"]["id"] == w["rec"]["id"] and row["interviewScheduled"] is None
    assert b["data"][1]["phase"] == "shortlisted"


async def test_client_report_per_requirement_and_phase_filter(client, make):
    w = await world(client, make)
    r = await client.get("/analytics/client-report",
                         params={"clientId": w["acme"]["id"], "jobId": w["be"]["id"]})
    b = r.json()
    assert b["job"] == {"id": w["be"]["id"], "name": "Backend Engineer"}
    assert b["meta"]["total"] == 3 and {x["position"] for x in b["data"]} == {"Backend Engineer"}
    # chips keep counting every phase even while one is selected
    r = await client.get("/analytics/client-report", params={
        "clientId": w["acme"]["id"], "jobId": w["be"]["id"], "phase": "shortlisted"})
    b = r.json()
    assert [x["candidateName"] for x in b["data"]] == ["Bob T"] and b["meta"]["total"] == 1
    assert b["summary"]["total"] == 3
    r = await client.get("/analytics/client-report", params={"clientId": w["acme"]["id"], "search": "frontend"})
    assert r.json()["meta"]["total"] == 3
    r = await client.get("/analytics/client-report", params={"clientId": w["acme"]["id"], "pageSize": 2, "page": 3})
    assert r.json()["meta"] == {"total": 6, "page": 3, "pageSize": 2} and len(r.json()["data"]) == 2


async def test_client_report_errors(client, make):
    w = await world(client, make)
    assert (await client.get("/analytics/client-report")).status_code == 422
    r = await client.get("/analytics/client-report", params={"clientId": "cli_nope"})
    assert r.status_code == 404
    r = await client.get("/analytics/client-report",
                         params={"clientId": w["acme"]["id"], "jobId": w["ops"]["id"]})
    assert r.status_code == 422 and "jobId" in r.json()["error"]["fields"]
    r = await client.get("/analytics/client-report", params={"clientId": w["acme"]["id"], "phase": "bogus"})
    assert r.status_code == 422
    r = await client.get("/analytics/client-report", params={"clientId": w["acme"]["id"], "jobId": "job_nope"})
    assert r.status_code == 404


async def test_interview_scheduled_flag(client, make):
    w = await world(client, make)
    carl, dina, bob = w["c"]["c"], w["c"]["d"], w["c"]["b"]

    async def iv(cand, rnd, days, job):
        r = await client.post("/interviews", json={
            "candidateId": cand["id"], "jobId": job["id"], "round": rnd,
            "interviewerId": w["rec"]["id"], "scheduledAt": at(days), "mode": "Online"})
        assert r.status_code == 201, r.text
        return r.json()

    await iv(carl, "Technical Round", 3, w["be"])
    later = await iv(carl, "Manager Round", 9, w["be"])  # later one must not win
    past = await iv(dina, "Technical Round", -2, w["fe"])  # past: ignored
    done = await iv(bob, "Screening", 2, w["be"])
    await client.patch(f"/interviews/{done['id']}", json={"status": "Completed"})  # not upcoming
    cancelled = await iv(dina, "Manager Round", 4, w["fe"])
    await client.patch(f"/interviews/{cancelled['id']}", json={"status": "Cancelled"})
    assert later and past

    r = await client.get("/analytics/client-report", params={"clientId": w["acme"]["id"], "sort": "firstName"})
    by = {x["candidateName"]: x["interviewScheduled"] for x in r.json()["data"]}
    assert by["Carl T"]["round"] == "Technical Round" and by["Carl T"]["mode"] == "Online"
    assert by["Carl T"]["scheduledAt"]
    assert by["Dina T"] is None and by["Bob T"] is None and by["Alice T"] is None


# ---- supply / demand -----------------------------------------------------------------------
async def test_supply_demand(client, make):
    w = await world(client, make)
    r = await client.get("/analytics/supply-demand")
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"data", "meta", "summary"} and b["meta"] == {"total": 3, "page": 1, "pageSize": 20}
    rows = {x["requirementName"]: x for x in b["data"]}
    assert [x["requirementName"] for x in b["data"]] == ["Backend Engineer", "Frontend Engineer", "DevOps"]
    be = rows["Backend Engineer"]
    assert set(be) == {"clientId", "clientName", "jobId", "requirementName", "jobStatus", "positionsOpened",
                       "candidatesSubmitted", "selected", "joined", "openGap", "coverage"}
    assert (be["clientName"], be["positionsOpened"], be["candidatesSubmitted"], be["joined"]) == ("Acme", 2, 3, 0)
    assert be["openGap"] == 2 and be["coverage"] == 1.5
    fe = rows["Frontend Engineer"]
    assert (fe["positionsOpened"], fe["candidatesSubmitted"], fe["joined"], fe["openGap"]) == (1, 3, 1, 0)
    ops = rows["DevOps"]
    assert (ops["jobStatus"], ops["selected"], ops["candidatesSubmitted"], ops["openGap"]) == ("On Hold", 1, 1, 3)
    assert b["summary"] == {"positionsOpened": 6, "candidatesSubmitted": 7, "selected": 1, "joined": 1, "openGap": 5}
    assert w["globex"]["id"]


async def test_supply_demand_filters_sort_and_empty_requirement(client, make):
    w = await world(client, make)
    empty = await mk_job(client, w["globex"]["id"], w["dep"]["id"], "Zero Supply", 2)
    assert empty
    r = await client.get("/analytics/supply-demand", params={"clientId": w["globex"]["id"]})
    assert [x["requirementName"] for x in r.json()["data"]] == ["DevOps", "Zero Supply"]
    z = next(x for x in r.json()["data"] if x["requirementName"] == "Zero Supply")
    assert (z["candidatesSubmitted"], z["openGap"], z["coverage"]) == (0, 2, 0.0)
    r = await client.get("/analytics/supply-demand", params={"jobStatus": "On Hold"})
    assert [x["requirementName"] for x in r.json()["data"]] == ["DevOps"]
    r = await client.get("/analytics/supply-demand", params={"search": "front"})
    assert r.json()["meta"]["total"] == 1
    r = await client.get("/analytics/supply-demand", params={"sort": "-openGap", "pageSize": 2})
    assert [x["requirementName"] for x in r.json()["data"]] == ["DevOps", "Backend Engineer"]
    assert r.json()["meta"]["total"] == 4 and r.json()["summary"]["positionsOpened"] == 8  # totals span all pages
    assert (await client.get("/analytics/supply-demand", params={"jobStatus": "Nope"})).status_code == 422
    assert (await client.get("/analytics/supply-demand", params={"clientId": "cli_x"})).status_code == 404


async def test_supply_demand_empty(client):
    r = await client.get("/analytics/supply-demand")
    assert r.json() == {"data": [], "meta": {"total": 0, "page": 1, "pageSize": 20},
                        "summary": {"positionsOpened": 0, "candidatesSubmitted": 0, "selected": 0,
                                    "joined": 0, "openGap": 0}}


# ---- permissions ---------------------------------------------------------------------------------
async def test_analytics_permissions(client, anon, login, make):
    w = await world(client, make)
    params = {"clientId": w["acme"]["id"]}
    assert (await anon.get("/analytics/client-report", params=params)).status_code == 401
    assert (await anon.get("/analytics/supply-demand")).status_code == 401

    async def user_with(perms, username):
        role = (await client.post("/roles", json={"name": f"R-{username}", "permissions": perms})).json()
        await client.post("/users", json={"username": username, "name": "U", "roleId": role["id"],
                                          "password": PW, "mustChangePassword": False})
        return await login(username, PW)

    no = await user_with(["recruitment:view"], "norep")
    for path, p in (("/analytics/client-report", params), ("/analytics/supply-demand", None)):
        r = await client.get(path, params=p, headers=no)
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    yes = await user_with(["analytics:view"], "withrep")
    assert (await client.get("/analytics/client-report", params=params, headers=yes)).status_code == 200
    assert (await client.get("/analytics/supply-demand", headers=yes)).status_code == 200
    assert date.today()
