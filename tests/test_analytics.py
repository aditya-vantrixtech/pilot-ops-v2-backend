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


# ---- pipeline reports (funnel / recruiters / sources) --------------------------------------------
async def mk_iv(client, w, cand, rnd, job, status=None):
    r = await client.post("/interviews", json={
        "candidateId": cand["id"], "jobId": job["id"], "round": rnd,
        "interviewerId": w["rec"]["id"], "scheduledAt": at(1), "mode": "Online"})
    assert r.status_code == 201, r.text
    if status:
        await client.patch(f"/interviews/{r.json()['id']}", json={"status": status})
    return r.json()


async def test_hiring_funnel(client, make):
    w = await world(client, make)
    # Finn (Rejected) had a Manager interview, so he reached L2; Alice's cancelled interview does not count
    await mk_iv(client, w, w["c"]["f"], "Manager Round", w["fe"])
    await mk_iv(client, w, w["c"]["a"], "HR Round", w["be"], status="Cancelled")
    r = await client.get("/analytics/hiring-funnel", params={"clientId": w["acme"]["id"]})
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["total"], b["rejected"]) == (6, 1)
    st = {x["phase"]: x["reached"] for x in b["stages"]}
    assert list(st) == ["applied", "shortlisted", "l1", "l2", "l3", "selected", "joined"]
    # Alice0 Bob1 Carl2 Dina3 Eve6(joined) Finn3(rejected, via interview)
    assert st == {"applied": 6, "shortlisted": 5, "l1": 4, "l2": 3, "l3": 1, "selected": 1, "joined": 1}
    first, l1 = b["stages"][0], b["stages"][2]
    assert first["conversionFromPrevious"] is None and first["conversionFromApplied"] is None
    assert l1["conversionFromPrevious"] == 0.8 and l1["conversionFromApplied"] == 0.6667
    # filters
    r = await client.get("/analytics/hiring-funnel", params={"jobId": w["be"]["id"]})
    assert r.json()["total"] == 3
    r = await client.get("/analytics/hiring-funnel", params={"dateFrom": "2999-01-01"})
    b = r.json()
    assert b["total"] == 0 and all(x["reached"] == 0 and x["conversionFromPrevious"] in (None,) for x in b["stages"])


async def test_pipeline_report_filter_errors(client, make):
    w = await world(client, make)
    for path in ("hiring-funnel", "recruiter-performance", "source-effectiveness"):
        url = f"/analytics/{path}"
        assert (await client.get(url, params={"clientId": "cli_x"})).status_code == 404
        assert (await client.get(url, params={"jobId": "job_x"})).status_code == 404
        assert (await client.get(url, params={"recruiterId": "emp_x"})).status_code == 404
        r = await client.get(url, params={"clientId": w["globex"]["id"], "jobId": w["be"]["id"]})
        assert r.status_code == 422 and "jobId" in r.json()["error"]["fields"]
        r = await client.get(url, params={"dateFrom": "2024-02-01", "dateTo": "2024-01-01"})
        assert r.status_code == 422 and "dateFrom" in r.json()["error"]["fields"]
        assert (await client.get(url, params={"dateFrom": "nope"})).status_code == 422


async def test_recruiter_performance(client, make):
    w = await world(client, make)
    rec2 = await make.employee(dep=w["dep"])
    ivy = await mk_cand(client, w["be"]["id"], rec2["id"], "Ivy", "Joined")
    await mk_cand(client, w["be"]["id"], rec2["id"], "Jon", "Rejected")
    await mk_iv(client, w, ivy, "Technical Round", w["be"])
    await mk_iv(client, w, w["c"]["c"], "Technical Round", w["be"], status="Completed")
    r = await client.get("/analytics/recruiter-performance")
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"data", "meta", "summary"} and b["meta"]["total"] == 2
    top, second = b["data"]  # default sort -candidates: rec (7) before rec2 (2)
    assert top["recruiter"]["id"] == w["rec"]["id"]
    assert set(top) == {"recruiter", "candidates", "shortlisted", "interviewed", "offered", "joined",
                        "rejected", "interviewRate", "offerRate", "joinRate"}
    # Alice0 Bob1 Carl2 Dina3 Eve6 Finn(rejected,0) Gus5 -> shortlisted 5, offered 2 (Eve, Gus)
    assert (top["candidates"], top["shortlisted"], top["interviewed"], top["offered"]) == (7, 5, 1, 2)
    assert (top["joined"], top["rejected"]) == (1, 1)
    assert top["joinRate"] == round(1 / 7, 4) and top["interviewRate"] == round(1 / 7, 4)
    assert (second["candidates"], second["joined"], second["rejected"], second["interviewed"]) == (2, 1, 1, 1)
    assert b["summary"] == {"candidates": 9, "shortlisted": 6, "interviewed": 2, "offered": 3,
                            "joined": 2, "rejected": 2, "joinRate": round(2 / 9, 4)}
    # sort, paging (summary spans all rows), search, filter
    r = await client.get("/analytics/recruiter-performance", params={"sort": "joinRate", "pageSize": 1})
    assert r.json()["data"][0]["recruiter"]["id"] == w["rec"]["id"] and r.json()["meta"]["total"] == 2
    assert r.json()["summary"]["candidates"] == 9
    r = await client.get("/analytics/recruiter-performance", params={"search": rec2["lastName"]})
    assert [x["recruiter"]["id"] for x in r.json()["data"]] == [rec2["id"]]
    r = await client.get("/analytics/recruiter-performance", params={"clientId": w["globex"]["id"]})
    assert [(x["recruiter"]["id"], x["candidates"]) for x in r.json()["data"]] == [(w["rec"]["id"], 1)]
    assert (await client.get("/analytics/recruiter-performance", params={"sort": "bogus"})).status_code == 200


async def test_recruiter_performance_empty(client):
    r = await client.get("/analytics/recruiter-performance")
    assert r.json()["data"] == [] and r.json()["summary"]["joinRate"] is None


async def test_source_effectiveness(client, make):
    w = await world(client, make)  # Alice is the only one with a source (LinkedIn)
    await mk_cand(client, w["be"]["id"], w["rec"]["id"], "Hal", "Joined", source="LinkedIn")
    await mk_cand(client, w["be"]["id"], w["rec"]["id"], "Ian", "Screening", source="Referral")
    await mk_cand(client, w["be"]["id"], w["rec"]["id"], "Jay", "Applied", source="  ")
    r = await client.get("/analytics/source-effectiveness")
    assert r.status_code == 200, r.text
    b = r.json()
    rows = {x["source"]: x for x in b["data"]}
    assert [x["source"] for x in b["data"]] == ["Unknown", "LinkedIn", "Referral"]  # by volume
    assert rows["Unknown"]["candidates"] == 7  # blanks and whitespace fold together
    li = rows["LinkedIn"]
    assert (li["candidates"], li["shortlisted"], li["joined"], li["offered"]) == (2, 1, 1, 1)
    assert (li["shortlistRate"], li["joinRate"], li["offerRate"]) == (0.5, 0.5, 0.5)
    assert rows["Referral"]["shortlisted"] == 1 and rows["Referral"]["joined"] == 0
    assert b["summary"]["candidates"] == 10 and b["summary"]["joined"] == 2
    r = await client.get("/analytics/source-effectiveness", params={"clientId": w["globex"]["id"]})
    assert [(x["source"], x["candidates"]) for x in r.json()["data"]] == [("Unknown", 1)]


# ---- time to fill --------------------------------------------------------------------------------
async def mk_offer(client, w, cand, job, status=None, ctc=1000, joining="2030-05-01", **kw):
    body = {"candidateId": cand["id"], "jobId": job["id"], "approvedById": w["rec"]["id"],
            "offeredCTC": ctc, "joiningDate": joining, "offerDate": "2030-04-01",
            "expiryDate": "2030-04-10", **kw}
    r = await client.post("/offers", json=body)
    assert r.status_code == 201, r.text
    o = r.json()
    if status and status != "Draft":
        assert (await client.post(f"/offers/{o['id']}/release")).status_code == 200
        if status != "Released":
            r = await client.patch(f"/offers/{o['id']}", json={"status": status})
            assert r.status_code == 200, r.text
    return o


async def test_time_to_fill(client, make):
    w = await world(client, make)
    today = date.today()
    # Backend (2 positions, posted via API => today): both joined, one by an accepted offer with a joining date
    for nm, days in (("Hal", 10), ("Ian", 30)):
        c = await mk_cand(client, w["be"]["id"], w["rec"]["id"], nm, "Joined")
        await mk_offer(client, w, c, w["be"], "Accepted", joining=(today + timedelta(days=days)).isoformat())
    r = await client.get("/analytics/time-to-fill")
    assert r.status_code == 200, r.text
    b = r.json()
    assert set(b) == {"data", "meta", "summary"}
    rows = {x["requirementName"]: x for x in b["data"]}
    assert set(rows) == {"Backend Engineer", "Frontend Engineer"}  # jobs without joins are omitted
    be = rows["Backend Engineer"]
    assert (be["vacancies"], be["joined"]) == (2, 2)
    assert (be["timeToFirstJoinDays"], be["timeToFillDays"]) == (10, 30)
    assert be["filledOn"] == (today + timedelta(days=30)).isoformat()
    fe = rows["Frontend Engineer"]  # Eve joined with no offer -> fallback to the date she was moved to Joined
    assert fe["joined"] == 1 and fe["filledOn"] == fe["firstJoinedOn"] and fe["timeToFillDays"] == 0
    s = b["summary"]
    assert (s["requirementsWithJoins"], s["requirementsFilled"]) == (2, 2)
    assert s["timeToFirstJoin"] == {"count": 2, "average": 5.0, "median": 5.0, "min": 0, "max": 10}
    assert s["timeToFill"]["max"] == 30
    # partially filled requirement: first join set, fill unset
    c = await mk_cand(client, w["ops"]["id"], w["rec"]["id"], "Kim", "Joined")
    r = await client.get("/analytics/time-to-fill", params={"clientId": w["globex"]["id"]})
    row = r.json()["data"][0]
    assert (row["joined"], row["vacancies"], row["filledOn"], row["timeToFillDays"]) == (1, 3, None, None)
    assert r.json()["summary"]["requirementsFilled"] == 0 and r.json()["summary"]["timeToFill"]["count"] == 0
    assert c
    r = await client.get("/analytics/time-to-fill", params={"sort": "-timeToFillDays", "pageSize": 1})
    assert r.json()["meta"]["total"] == 3 and r.json()["data"][0]["requirementName"] == "Backend Engineer"
    r = await client.get("/analytics/time-to-fill", params={"search": "front"})
    assert [x["requirementName"] for x in r.json()["data"]] == ["Frontend Engineer"]
    r = await client.get("/analytics/time-to-fill", params={"dateFrom": "2999-01-01"})
    assert r.json()["data"] == [] and r.json()["summary"]["timeToFill"]["average"] is None
    assert (await client.get("/analytics/time-to-fill", params={"clientId": "cli_x"})).status_code == 404
    r = await client.get("/analytics/time-to-fill", params={"dateFrom": "2024-02-01", "dateTo": "2024-01-01"})
    assert r.status_code == 422


# ---- offers --------------------------------------------------------------------------------------
async def test_offer_analytics(client, make):
    w = await world(client, make)
    rec, be = w["rec"], w["be"]

    async def cand(nm, status, cur, exp):
        return await mk_cand(client, be["id"], rec["id"], nm, status, currentCTC=cur, expectedCTC=exp)

    a = await cand("Oa", "Joined", 800, 1000)          # accepted + joined, +25% hike, 0% gap
    b = await cand("Ob", "Offer Released", 1000, 1000)  # accepted, joining date passed, not joined
    c = await cand("Oc", "Offer Released", 0, 1000)    # rejected, -10% gap, no hike (current 0)
    d = await cand("Od", "Offer Released", 500, 500)   # expired
    e = await cand("Oe", "Offer Released", 500, 500)   # released, pending
    f = await cand("Of", "Screening", 500, 500)        # draft
    await mk_offer(client, w, a, be, "Accepted", ctc=1000, joining="2024-01-10")
    await mk_offer(client, w, b, be, "Accepted", ctc=1000, joining="2024-01-10")
    await mk_offer(client, w, c, be, "Rejected", ctc=900)
    await mk_offer(client, w, d, be, "Expired", ctc=500)
    await mk_offer(client, w, e, be, "Released", ctc=500)
    await mk_offer(client, w, f, be, "Draft", ctc=500)
    r = await client.get("/analytics/offers")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"summary", "byStatus", "byClient"}
    assert {x["status"]: x["count"] for x in body["byStatus"]} == {
        "Draft": 1, "Released": 1, "Accepted": 2, "Rejected": 1, "Expired": 1}
    s = body["summary"]
    assert (s["total"], s["issued"], s["accepted"], s["rejected"], s["expired"], s["pending"]) == (6, 5, 2, 1, 1, 1)
    assert s["acceptanceRate"] == 0.4 and s["decidedAcceptanceRate"] == 0.5
    assert (s["joined"], s["acceptedNotJoined"], s["joinRate"]) == (1, 1, 0.5)
    assert s["currency"] == "INR" and s["avgOfferedCtc"] == 780.0  # (1000+1000+900+500+500)/5
    assert s["avgHikePercent"] == round((25 + 0 + 0 + 0) / 4, 2)  # candidates with a current CTC > 0 (Oc has 0)
    assert s["avgNegotiationGapPercent"] == round((0 + 0 - 10 + 0 + 0) / 5, 2)
    assert body["byClient"] == [{"clientId": w["acme"]["id"], "clientName": "Acme", "issued": 5,
                                 "accepted": 2, "rejected": 1, "expired": 1, "acceptanceRate": 0.4}]
    # filters
    r = await client.get("/analytics/offers", params={"clientId": w["globex"]["id"]})
    assert r.json()["summary"]["total"] == 0 and r.json()["summary"]["acceptanceRate"] is None
    assert r.json()["summary"]["avgOfferedCtc"] is None and r.json()["byClient"] == []
    r = await client.get("/analytics/offers", params={"dateFrom": "2030-04-02"})
    assert r.json()["summary"]["total"] == 0
    r = await client.get("/analytics/offers", params={"jobId": be["id"], "dateTo": "2030-04-01"})
    assert r.json()["summary"]["total"] == 6
    assert (await client.get("/analytics/offers", params={"jobId": "job_x"})).status_code == 404
    assert (await client.get("/analytics/offers", params={"clientId": "cli_x"})).status_code == 404
    r = await client.get("/analytics/offers", params={"dateFrom": "2031-01-01", "dateTo": "2030-01-01"})
    assert r.status_code == 422


async def test_offer_analytics_mixed_currency(client, make):
    w = await world(client, make)
    a = await mk_cand(client, w["be"]["id"], w["rec"]["id"], "Ua", "Offer Released")
    b = await mk_cand(client, w["be"]["id"], w["rec"]["id"], "Ub", "Offer Released")
    await mk_offer(client, w, a, w["be"], "Released", currency="INR")
    await mk_offer(client, w, b, w["be"], "Released", currency="USD")
    s = (await client.get("/analytics/offers")).json()["summary"]
    assert s["currency"] is None and s["avgOfferedCtc"] is None and s["issued"] == 2


NEW_REPORTS = [
    "/analytics/hiring-funnel", "/analytics/recruiter-performance", "/analytics/source-effectiveness",
    "/analytics/time-to-fill", "/analytics/offers",
]


# ---- permissions ---------------------------------------------------------------------------------
async def test_analytics_permissions(client, anon, login, make):
    w = await world(client, make)
    params = {"clientId": w["acme"]["id"]}
    assert (await anon.get("/analytics/client-report", params=params)).status_code == 401
    assert (await anon.get("/analytics/supply-demand")).status_code == 401
    for p in NEW_REPORTS:
        assert (await anon.get(p)).status_code == 401

    async def user_with(perms, username):
        role = (await client.post("/roles", json={"name": f"R-{username}", "permissions": perms})).json()
        await client.post("/users", json={"username": username, "name": "U", "roleId": role["id"],
                                          "password": PW, "mustChangePassword": False})
        return await login(username, PW)

    no = await user_with(["recruitment:view"], "norep")
    for path, p in (("/analytics/client-report", params), ("/analytics/supply-demand", None)):
        r = await client.get(path, params=p, headers=no)
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    for p in NEW_REPORTS:
        assert (await client.get(p, headers=no)).status_code == 403
    yes = await user_with(["analytics:view"], "withrep")
    for p in NEW_REPORTS:
        assert (await client.get(p, headers=yes)).status_code == 200
    assert (await client.get("/analytics/client-report", params=params, headers=yes)).status_code == 200
    assert (await client.get("/analytics/supply-demand", headers=yes)).status_code == 200
    assert date.today()
