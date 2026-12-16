import os
from datetime import UTC, datetime, timedelta

import pytest


@pytest.fixture
async def world(client, make):
    """A client, a department, a recruiter, three skills and an open job needing two of them."""
    dep = await make.department("Delivery")
    recruiter = await make.employee(dep, None, firstName="Rhea")
    skills = {}
    for name, aliases in [("JavaScript", ["JS"]), ("React", ["ReactJS"]), ("Python", [])]:
        r = await client.post("/skills", json={"name": name, "aliases": aliases, "category": "Tech"})
        assert r.status_code == 201, r.text
        skills[name] = r.json()
    r = await client.post("/clients", json={"name": "Acme Corp", "industry": "Retail"})
    acme = r.json()
    r = await client.post(
        "/jobs",
        json={
            "title": "Frontend Engineer",
            "clientId": acme["id"],
            "departmentId": dep["id"],
            "skillIds": [skills["JavaScript"]["id"], skills["React"]["id"]],
            "vacancies": 2,
        },
    )
    assert r.status_code == 201, r.text
    return {"dep": dep, "recruiter": recruiter, "skills": skills, "client": acme, "job": r.json()}


async def _candidate(client, w, **kw):
    n = os.urandom(3).hex()
    body = {
        "firstName": "Cara",
        "lastName": f"C{n}",
        "email": f"cara.{n}@example.com",
        "jobId": w["job"]["id"],
        "recruiterId": w["recruiter"]["id"],
        **kw,
    }
    r = await client.post("/candidates", json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---- skills -----------------------------------------------------------------
async def test_skills_crud_counts_and_delete_guard(client, world):
    js = world["skills"]["JavaScript"]
    got = (await client.get(f"/skills/{js['id']}")).json()
    assert got["jobCount"] == 1 and got["candidateCount"] == 0 and got["aliases"] == ["JS"]
    await _candidate(client, world, skillIds=[js["id"]])
    assert (await client.get(f"/skills/{js['id']}")).json()["candidateCount"] == 1

    assert (await client.delete(f"/skills/{js['id']}")).status_code == 409
    py = world["skills"]["Python"]
    assert (await client.delete(f"/skills/{py['id']}")).status_code == 204

    dup = await client.post("/skills", json={"name": "javascript"})
    assert dup.status_code == 409
    r = await client.patch(f"/skills/{js['id']}", json={"status": "Inactive"})
    assert r.json()["status"] == "Inactive"
    r = await client.get("/skills", params={"status": "Inactive"})
    assert r.json()["meta"]["total"] == 1
    assert (await client.get("/skills", params={"search": "react"})).json()["meta"]["total"] == 1


# ---- clients / jobs -----------------------------------------------------------
async def test_client_counts_children_and_stats(client, world):
    c1 = await _candidate(client, world)
    await _candidate(client, world)
    await client.patch(f"/candidates/{c1['id']}/status", json={"status": "Joined"})
    acme = world["client"]

    got = (await client.get(f"/clients/{acme['id']}")).json()
    assert got["jobCount"] == 1 and got["candidateCount"] == 2
    assert (await client.get(f"/clients/{acme['id']}/jobs")).json()["meta"]["total"] == 1
    assert (await client.get(f"/clients/{acme['id']}/candidates")).json()["meta"]["total"] == 2
    stats = (await client.get(f"/clients/{acme['id']}/stats")).json()
    assert stats["jobCount"] == 1 and stats["openJobCount"] == 1
    assert stats["candidateCount"] == 2 and stats["joinedCount"] == 1
    assert {p["status"]: p["count"] for p in stats["pipeline"]}["Applied"] == 1

    assert (await client.delete(f"/clients/{acme['id']}")).status_code == 409
    assert (await client.post("/clients", json={"name": "ACME corp"})).status_code == 409
    assert (await client.get("/clients/cli_nope/stats")).status_code == 404


async def test_job_refs_counts_filters_and_validation(client, world):
    job = world["job"]
    assert job["client"] == {"id": world["client"]["id"], "name": "Acme Corp"}
    assert job["department"]["name"] == "Delivery"
    assert sorted(s["name"] for s in job["skills"]) == ["JavaScript", "React"]
    assert job["applicantCount"] == 0 and job["postedDate"]

    await _candidate(client, world)
    assert (await client.get(f"/jobs/{job['id']}")).json()["applicantCount"] == 1
    r = await client.get("/jobs", params={"clientId": world["client"]["id"], "status": "Open"})
    assert r.json()["meta"]["total"] == 1
    assert (await client.get("/jobs", params={"status": "Closed"})).json()["meta"]["total"] == 0
    assert (await client.get("/jobs", params={"search": "frontend"})).json()["meta"]["total"] == 1

    bad = await client.post("/jobs", json={"title": "x", "clientId": "cli_x", "departmentId": "dep_x", "skillIds": ["skl_x"]})
    assert bad.status_code == 422
    assert {"clientId", "departmentId", "skillIds"} <= set(bad.json()["error"]["fields"])

    r = await client.patch(f"/jobs/{job['id']}", json={"status": "On Hold", "skillIds": []})
    assert r.json()["status"] == "On Hold" and r.json()["skills"] == []
    assert (await client.delete(f"/jobs/{job['id']}")).status_code == 409


async def test_job_applicants_and_pipeline(client, world):
    a = await _candidate(client, world)
    await _candidate(client, world)
    await client.patch(f"/candidates/{a['id']}/status", json={"status": "Technical Round"})
    job_id = world["job"]["id"]
    assert (await client.get(f"/jobs/{job_id}/applicants")).json()["meta"]["total"] == 2
    pipe = (await client.get(f"/jobs/{job_id}/pipeline")).json()
    assert [p["status"] for p in pipe] == [
        "Applied", "Screening", "Technical Round", "Manager Round", "HR Round", "Offer Released", "Joined", "Rejected",
    ]
    assert {p["status"]: p["count"] for p in pipe}["Applied"] == 1
    assert {p["status"]: p["count"] for p in pipe}["Technical Round"] == 1


# ---- candidates ---------------------------------------------------------------
async def test_candidate_create_refs_defaults_and_patch(client, world):
    js = world["skills"]["JavaScript"]
    c = await _candidate(client, world, skillIds=[js["id"]], source="LinkedIn", currentCTC=100, expectedCTC=150, experience=4.5, noticePeriod=30)
    assert c["status"] == "Applied" and c["job"]["name"] == "Frontend Engineer"
    assert c["recruiter"]["id"] == world["recruiter"]["id"] and c["reference"] is None
    assert c["skills"] == [{"id": js["id"], "name": "JavaScript"}]
    assert c["resumeDocId"] is None and c["resumeUrl"] is None
    assert c["currentCTC"] == 100 and c["experience"] == 4.5 and c["noticePeriod"] == 30

    r = await client.patch(f"/candidates/{c['id']}", json={"expectedCTC": 200, "referenceId": world["recruiter"]["id"]})
    assert r.json()["expectedCTC"] == 200 and r.json()["reference"]["id"] == world["recruiter"]["id"]
    assert (await client.patch(f"/candidates/{c['id']}/status", json={"status": "Nope"})).status_code == 422
    r = await client.patch(f"/candidates/{c['id']}/status", json={"status": "HR Round"})
    assert r.json()["status"] == "HR Round"

    bad = await client.post("/candidates", json={"firstName": "x", "email": "e", "jobId": "job_x", "recruiterId": "emp_x", "referenceId": "emp_y"})
    assert bad.status_code == 422
    assert {"jobId", "recruiterId", "referenceId"} <= set(bad.json()["error"]["fields"])


async def test_candidate_list_filters(client, world):
    a = await _candidate(client, world, firstName="Zoe", source="Referral")
    b = await _candidate(client, world, firstName="Adam", source="LinkedIn", currentCompany="Globex")
    await client.patch(f"/candidates/{b['id']}/status", json={"status": "Screening"})

    def ids(r):
        return [x["id"] for x in r.json()["data"]]

    assert ids(await client.get("/candidates", params={"source": "Referral"})) == [a["id"]]
    assert ids(await client.get("/candidates", params={"status": "Screening"})) == [b["id"]]
    assert ids(await client.get("/candidates", params={"search": "globex"})) == [b["id"]]
    assert ids(await client.get("/candidates", params={"recruiterId": world["recruiter"]["id"], "sort": "firstName"})) == [b["id"], a["id"]]
    assert (await client.get("/candidates", params={"jobId": "job_other"})).json()["meta"]["total"] == 0


async def test_candidate_documents_resume_and_notes(client, world):
    c = await _candidate(client, world)
    base = f"/candidates/{c['id']}"
    r = await client.post(f"{base}/documents", data={"type": "Resume"}, files={"file": ("cv.pdf", b"%PDF cv", "application/pdf")})
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["type"] == "Resume" and doc["sizeBytes"] == 7 and doc["uploadedBy"] == {"id": "usr_superadmin", "name": "Super Admin"}
    assert (await client.get(doc["url"].split("/api/v1", 1)[1])).content == b"%PDF cv"

    got = (await client.get(base)).json()
    assert got["resumeDocId"] == doc["id"] and got["resumeUrl"] == doc["url"]

    await client.post(f"{base}/documents", data={"type": "ID Proof"}, files={"file": ("id.png", b"x")})
    assert (await client.post(f"{base}/documents", data={"type": "Selfie"}, files={"file": ("a", b"x")})).status_code == 422
    assert len((await client.get(f"{base}/documents")).json()) == 2
    assert (await client.get(base)).json()["resumeDocId"] == doc["id"]  # only Resume-type counts

    assert (await client.delete(f"{base}/documents/{doc['id']}")).status_code == 204
    assert (await client.get(base)).json()["resumeDocId"] is None
    assert (await client.delete(f"{base}/documents/{doc['id']}")).status_code == 404

    r = await client.post(f"{base}/notes", json={"message": "Strong communicator"})
    assert r.status_code == 201 and r.json()["author"]["name"] == "Super Admin"
    await client.post(f"{base}/notes", json={"message": "Second"})
    notes = (await client.get(f"{base}/notes")).json()
    assert [n["message"] for n in notes] == ["Second", "Strong communicator"]
    assert (await client.post(f"{base}/notes", json={"message": ""})).status_code == 422
    assert (await client.get("/candidates/cnd_x/notes")).status_code == 404


# ---- interviews ---------------------------------------------------------------
def _iv(world, cand, **kw):
    return {
        "candidateId": cand["id"],
        "jobId": world["job"]["id"],
        "round": "Technical Round",
        "interviewerId": world["recruiter"]["id"],
        "scheduledAt": "2030-03-10T10:00:00Z",
        "mode": "Online",
        **kw,
    }


async def test_interview_lifecycle(client, world):
    cand = await _candidate(client, world)
    r = await client.post("/interviews", json=_iv(world, cand, meetingLink="https://meet/x"))
    assert r.status_code == 201, r.text
    iv = r.json()
    assert iv["status"] == "Scheduled" and iv["duration"] == 60
    assert iv["candidate"]["id"] == cand["id"] and iv["job"]["name"] == "Frontend Engineer"
    assert iv["interviewer"]["id"] == world["recruiter"]["id"]

    r = await client.patch(f"/interviews/{iv['id']}", json={"scheduledAt": "2030-03-11T10:00:00Z"})
    assert r.json()["status"] == "Rescheduled"
    r = await client.patch(f"/interviews/{iv['id']}", json={"status": "Completed", "feedback": "Solid", "rating": 4, "recommendation": "Hire"})
    done = r.json()
    assert done["status"] == "Completed" and done["rating"] == 4 and done["recommendation"] == "Hire"
    r = await client.patch(f"/interviews/{iv['id']}", json={"scheduledAt": "2030-04-01T10:00:00Z"})
    assert r.status_code == 409  # completed interview needs an explicit status to move
    assert (await client.patch(f"/interviews/{iv['id']}", json={"rating": 9})).status_code == 422
    assert (await client.patch(f"/interviews/{iv['id']}", json={"status": "Cancelled"})).json()["status"] == "Cancelled"

    bad = await client.post("/interviews", json=_iv(world, cand, interviewerId="emp_x", jobId="job_x", candidateId="cnd_x"))
    assert bad.status_code == 422
    assert {"interviewerId", "jobId", "candidateId"} <= set(bad.json()["error"]["fields"])
    assert (await client.post("/interviews", json=_iv(world, cand, mode="Carrier pigeon"))).status_code == 422


async def test_interview_filters_and_candidate_listing(client, world):
    c1, c2 = await _candidate(client, world), await _candidate(client, world)
    a = (await client.post("/interviews", json=_iv(world, c1, scheduledAt="2030-03-10T23:30:00Z"))).json()
    b = (await client.post("/interviews", json=_iv(world, c2, scheduledAt="2030-03-12T09:00:00Z"))).json()
    await client.patch(f"/interviews/{b['id']}", json={"status": "Cancelled"})

    def ids(r):
        return {x["id"] for x in r.json()["data"]}

    assert ids(await client.get("/interviews", params={"candidateId": c1["id"]})) == {a["id"]}
    assert ids(await client.get("/interviews", params={"status": "Cancelled"})) == {b["id"]}
    assert ids(await client.get("/interviews", params={"from": "2030-03-11", "to": "2030-03-12"})) == {b["id"]}
    assert ids(await client.get("/interviews", params={"from": "2030-03-10", "to": "2030-03-10"})) == {a["id"]}  # date `to` is inclusive
    assert ids(await client.get("/interviews", params={"to": "2030-03-09"})) == set()
    assert ids(await client.get("/interviews", params={"from": "2030-03-10T23:31:00Z"})) == {b["id"]}
    assert (await client.get("/interviews", params={"from": "yesterday"})).status_code == 422
    assert ids(await client.get(f"/candidates/{c2['id']}/interviews")) == {b["id"]}
    assert (await client.delete(f"/candidates/{c1['id']}")).status_code == 409  # has an interview


# ---- offers -------------------------------------------------------------------
def _offer(world, cand, **kw):
    return {
        "candidateId": cand["id"],
        "jobId": world["job"]["id"],
        "approvedById": world["recruiter"]["id"],
        "offeredCTC": 1800000,
        "currency": "INR",
        "joiningDate": "2030-05-01",
        "offerDate": "2030-04-01",
        "expiryDate": "2030-04-15",
        **kw,
    }


async def test_offer_flow(client, world):
    cand = await _candidate(client, world)
    r = await client.post("/offers", json=_offer(world, cand))
    assert r.status_code == 201, r.text
    off = r.json()
    assert off["status"] == "Draft" and off["offeredCTC"] == 1800000 and off["currency"] == "INR"
    assert off["approvedBy"]["id"] == world["recruiter"]["id"] and off["candidate"]["id"] == cand["id"]

    # Draft cannot be accepted; terms are editable while Draft
    assert (await client.patch(f"/offers/{off['id']}", json={"status": "Accepted"})).status_code == 409
    r = await client.patch(f"/offers/{off['id']}", json={"offeredCTC": 2000000})
    assert r.json()["offeredCTC"] == 2000000

    r = await client.post(f"/offers/{off['id']}/release")
    assert r.json()["status"] == "Released"
    assert (await client.post(f"/offers/{off['id']}/release")).status_code == 409
    assert (await client.patch(f"/offers/{off['id']}", json={"offeredCTC": 1})).status_code == 409
    assert (await client.patch(f"/offers/{off['id']}", json={"remarks": "Negotiated"})).json()["remarks"] == "Negotiated"
    assert (await client.patch(f"/offers/{off['id']}", json={"status": "Released"})).status_code == 422

    r = await client.patch(f"/offers/{off['id']}", json={"status": "Accepted"})
    assert r.json()["status"] == "Accepted"
    assert (await client.patch(f"/offers/{off['id']}", json={"status": "Rejected"})).status_code == 409

    assert (await client.get(f"/candidates/{cand['id']}/offers")).json()["meta"]["total"] == 1
    assert (await client.delete(f"/candidates/{cand['id']}")).status_code == 409


async def test_offer_validation_filters_and_stats(client, world):
    c1, c2, c3 = [await _candidate(client, world) for _ in range(3)]
    bad = await client.post("/offers", json=_offer(world, c1, expiryDate="2030-03-01"))
    assert bad.status_code == 422 and "expiryDate" in bad.json()["error"]["fields"]
    assert (await client.post("/offers", json=_offer(world, c1, offeredCTC=0))).status_code == 422
    r = await client.post("/offers", json=_offer(world, c1, candidateId="cnd_x", approvedById="emp_x"))
    assert {"candidateId", "approvedById"} <= set(r.json()["error"]["fields"])

    empty = (await client.get("/offers/stats")).json()
    assert empty["total"] == 0 and empty["acceptanceRate"] is None

    o1 = (await client.post("/offers", json=_offer(world, c1))).json()
    o2 = (await client.post("/offers", json=_offer(world, c2))).json()
    await client.post("/offers", json=_offer(world, c3))  # stays Draft
    for o in (o1, o2):
        await client.post(f"/offers/{o['id']}/release")
    await client.patch(f"/offers/{o1['id']}", json={"status": "Accepted"})
    await client.patch(f"/offers/{o2['id']}", json={"status": "Expired"})

    stats = (await client.get("/offers/stats")).json()
    by = {s["status"]: s["count"] for s in stats["byStatus"]}
    assert stats["total"] == 3 and by == {"Draft": 1, "Released": 0, "Accepted": 1, "Rejected": 0, "Expired": 1}
    assert stats["acceptanceRate"] == 0.5
    assert (await client.get("/offers", params={"status": "Accepted"})).json()["meta"]["total"] == 1
    assert (await client.get("/offers", params={"candidateId": c3["id"]})).json()["meta"]["total"] == 1
    assert (await client.get("/offers", params={"jobId": "job_other"})).json()["meta"]["total"] == 0


# ---- matching -----------------------------------------------------------------
async def test_matches_rank_employees_and_candidates(client, make, world):
    sk = world["skills"]
    js, react, py = sk["JavaScript"]["id"], sk["React"]["id"], sk["Python"]["id"]
    # an employee with both required skills; one with only JS; one with an unrelated skill
    both = await make.employee(firstName="Both", skillIds=[js, react], currentSalary=100, noticePeriod="45 days", experience=6)
    await make.employee(firstName="OnlyJs", skillIds=[js])
    await make.employee(firstName="Pyton", skillIds=[py])
    ext_full = await _candidate(client, world, firstName="Ext", skillIds=[js, react], currentCTC=90, expectedCTC=120, noticePeriod=15, currentCompany="Globex")
    ext_rejected = await _candidate(client, world, firstName="Gone", skillIds=[js, react])
    await client.patch(f"/candidates/{ext_rejected['id']}/status", json={"status": "Rejected"})
    # alias: a *different* skill record named "JS" would match via alias; simulate with ReactJS holder
    alias_skill = (await client.post("/skills", json={"name": "ReactJS"})).json()
    alias_holder = await _candidate(client, world, firstName="Alias", skillIds=[alias_skill["id"]])

    job_id = world["job"]["id"]
    r = await client.get(f"/jobs/{job_id}/matches")
    assert r.status_code == 200
    data = r.json()["data"]
    names = [m["name"].split()[0] for m in data]
    assert names[:2] in (["Both", "Ext"], ["Ext", "Both"])  # 100% each, ordered by name
    assert names[2:] == ["Alias", "OnlyJs"] or names[2:] == ["OnlyJs", "Alias"]
    assert "Pyton" not in names and "Gone" not in names

    m = {x["subjectId"]: x for x in data}
    assert m[both["id"]]["matchPercentage"] == 100 and m[both["id"]]["type"] == "Employee"
    assert m[both["id"]]["id"] == f"{job_id}:{both['id']}"
    assert m[both["id"]]["noticePeriod"] == 45 and m[both["id"]]["currentCompany"] == "VantrixTech"
    assert m[both["id"]]["profileUrl"] == f"/employees/{both['id']}"
    e = m[ext_full["id"]]
    assert e["type"] == "External Candidate" and e["expectedSalary"] == 120 and e["currentCompany"] == "Globex"
    assert e["profileUrl"] == f"/recruitment/candidates/{ext_full['id']}"
    assert sorted(s["name"] for s in e["matchedSkills"]) == ["JavaScript", "React"]
    assert m[alias_holder["id"]]["matchPercentage"] == 50  # "ReactJS" alias of React satisfies 1 of 2
    only_js = next(x for x in data if x["name"].startswith("OnlyJs"))
    assert only_js["matchPercentage"] == 50 and [s["name"] for s in only_js["matchedSkills"]] == ["JavaScript"]
    assert r.json()["meta"]["total"] == 4

    page2 = (await client.get(f"/jobs/{job_id}/matches", params={"page": 2, "pageSize": 3})).json()
    assert len(page2["data"]) == 1 and page2["meta"] == {"page": 2, "pageSize": 3, "total": 4}


async def test_matches_job_without_skills_is_empty_not_nan(client, make, world):
    await make.employee(skillIds=[world["skills"]["Python"]["id"]])
    r = await client.post("/jobs", json={"title": "Generalist", "clientId": world["client"]["id"], "departmentId": world["dep"]["id"]})
    r = await client.get(f"/jobs/{r.json()['id']}/matches")
    assert r.status_code == 200 and r.json()["data"] == [] and r.json()["meta"]["total"] == 0
    assert (await client.get("/jobs/job_x/matches")).status_code == 404


def test_match_rounding_is_half_up_and_capped_by_required():
    from types import SimpleNamespace as S

    from app.services.matching import match

    req = [S(id=str(i), name=f"s{i}", aliases=[f"a{i}", f"b{i}"]) for i in range(8)]
    have = [S(id="x", name="s0", aliases=["a1", "b1"]), S(id="y", name="s2", aliases=[])]
    matched, pct = match(req, have)
    assert [s.id for s in matched] == ["0", "1", "2"] and pct == 38  # 3/8 = 37.5 -> 38 (JS Math.round)
    assert match([], have) == ([], 0)
    assert match(req, []) == ([], 0)


def test_parse_experience():
    from app.services.matching import parse_experience

    assert parse_experience("3-5 years") == (3, 5)
    assert parse_experience("5 to 3 yrs") == (3, 5)
    assert parse_experience("5+ years") == (5, None)
    assert parse_experience("2 years") == (2, None)
    assert parse_experience("") == (None, None)


def test_skill_index_bitmask_counts_each_required_group_once():
    from types import SimpleNamespace as S

    from app.services.matching import SkillGroups, SkillIndex

    react = S(id="r", name="React", aliases=["ReactJS"])
    react_dot = S(id="rd", name="React.js", aliases=[])  # separate record, same normalised token as "ReactJS"
    js = S(id="j", name="JS", aliases=["JavaScript"])
    go = S(id="g", name="Go", aliases=[])
    groups = SkillGroups([react, react_dot, js, go])
    idx = SkillIndex([react, react_dot, js], groups)  # React and React.js are one requirement
    assert idx.full == 0b11 and sorted(idx.wanted_skill_ids()) == ["j", "r", "rd"]
    m = idx.bit_for("rd") | idx.bit_for("j")
    assert m == idx.full and idx.ratio(m) == 1.0
    assert [s.id for s in idx.matched(idx.bit_for("rd"))] == ["r", "rd"]
    assert idx.bit_for("g") == 0 and idx.bit_for("unknown") == 0
    assert SkillIndex([], groups).ratio(0) == 0.0


def test_normalize_keeps_plus_and_hash():
    from app.services.matching import normalize

    assert normalize("React.js") == normalize("ReactJS") == normalize("react js") == "reactjs"
    assert len({normalize("C"), normalize("C++"), normalize("C#")}) == 3
    assert normalize(" .NET ") == "net" and normalize(None) == ""


def test_skill_groups_union_find_is_transitive():
    from types import SimpleNamespace as S

    from app.services.matching import SkillGroups

    a, b, c, d = (S(id="a", name="A", aliases=["x"]), S(id="b", name="B", aliases=["X", "y"]),
                  S(id="c", name="C", aliases=["Y"]), S(id="d", name="D", aliases=[]))
    g = SkillGroups([a, b, c, d])
    assert g.group("a") == g.group("b") == g.group("c") != g.group("d")
    assert sorted(g.members(g.group("a"))) == ["a", "b", "c"]
    assert g.group_of_token("y") == g.group("a") and g.group_of_token("nope") is None


async def test_matches_use_normalised_aliases_and_skip_non_overlapping(client, make, world):
    react = world["skills"]["React"]["id"]
    react_dot = (await client.post("/skills", json={"name": "React.js"})).json()
    holder = await _candidate(client, world, firstName="Dotted", skillIds=[react_dot["id"]])
    other = await _candidate(client, world, firstName="Other", skillIds=[world["skills"]["Python"]["id"]])
    job = await client.post(
        "/jobs",
        json={"title": "React only", "clientId": world["client"]["id"], "departmentId": world["dep"]["id"], "skillIds": [react]},
    )
    r = (await client.get(f"/jobs/{job.json()['id']}/matches")).json()
    ids = [x["subjectId"] for x in r["data"]]
    assert holder["id"] in ids and other["id"] not in ids
    assert r["meta"]["total"] == len(ids)
    m = next(x for x in r["data"] if x["subjectId"] == holder["id"])
    assert m["skillMatchPercentage"] == 100 and [s["name"] for s in m["matchedSkills"]] == ["React"]


def test_score_blends_criteria_and_skips_unspecified_ones():
    from app.services.matching import JobCriteria, Person, score

    skills_only = JobCriteria()
    assert score(skills_only, 0.5, Person(9, 999, 90, "x")) == (50, {"skills": 50})  # nothing else applies

    c = JobCriteria(exp_min=3, exp_max=5, budget_max=100, max_notice_days=30, places=frozenset({"pune"}))
    perfect = Person(4, 90, 15, "Pune")
    assert score(c, 1.0, perfect)[0] == 100
    over_budget = Person(4, 150, 15, "Pune")  # 50% over budget -> salary 0.5
    assert score(c, 1.0, over_budget)[1]["salary"] == 50
    assert score(c, 1.0, over_budget)[0] < 100
    far = Person(1, 90, 120, "Delhi")  # under-qualified, long notice, wrong city
    b = score(c, 1.0, far)[1]
    assert b["experience"] == 33 and b["notice"] == 0 and b["location"] == 0
    assert score(c, 1.0, Person(None, None, None, None))[1]["experience"] == 50  # unknown -> neutral
    assert score(JobCriteria(remote=True), 1.0, Person(1, 1, 1, "anywhere"))[1]["location"] == 100


async def test_matches_use_experience_salary_notice_and_location(client, make, world):
    js, react = world["skills"]["JavaScript"]["id"], world["skills"]["React"]["id"]
    job_id = world["job"]["id"]
    patched = await client.patch(
        f"/jobs/{job_id}",
        json={"experience": "3-5 years", "location": "Pune", "budgetMax": 100, "maxNoticeDays": 30},
    )
    assert patched.status_code == 200
    assert patched.json()["budgetMax"] == 100 and patched.json()["maxNoticeDays"] == 30

    fit = await _candidate(client, world, firstName="Fit", skillIds=[js, react], experience=4, expectedCTC=90, noticePeriod=15, location="Pune")
    poor = await _candidate(client, world, firstName="Poor", skillIds=[js, react], experience=1, expectedCTC=200, noticePeriod=120, location="Delhi")
    data = (await client.get(f"/jobs/{job_id}/matches")).json()["data"]
    m = {x["subjectId"]: x for x in data}
    assert m[fit["id"]]["matchPercentage"] == 100
    assert m[poor["id"]]["skillMatchPercentage"] == 100 and m[poor["id"]]["matchPercentage"] < 60
    assert set(m[fit["id"]]["scoreBreakdown"]) == {"skills", "experience", "salary", "notice", "location"}
    assert data[0]["subjectId"] == fit["id"]


async def test_datetimes_are_utc_iso(client, world):
    cand = await _candidate(client, world)
    soon = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    iv = (await client.post("/interviews", json=_iv(world, cand, scheduledAt=soon))).json()
    assert iv["scheduledAt"].endswith(("Z", "+00:00"))


# ---- publish job ----------------------------------------------------------------
async def test_publish_job(client, world):
    from datetime import date, timedelta

    job_id = world["job"]["id"]
    assert (await client.post(f"/jobs/{job_id}/publish")).status_code == 409  # already Open

    await client.patch(f"/jobs/{job_id}", json={"status": "On Hold"})
    r = await client.post(f"/jobs/{job_id}/publish")
    assert r.status_code == 200 and r.json()["status"] == "Open"
    assert r.json()["client"]["id"] == world["client"]["id"]

    # a Closed job whose closing date has passed must be updated first
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    await client.patch(f"/jobs/{job_id}", json={"status": "Closed", "closingDate": yesterday})
    r = await client.post(f"/jobs/{job_id}/publish")
    assert r.status_code == 422 and "closingDate" in r.json()["error"]["fields"]
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    await client.patch(f"/jobs/{job_id}", json={"closingDate": tomorrow, "postedDate": (date.today() + timedelta(days=10)).isoformat()})
    r = await client.post(f"/jobs/{job_id}/publish")
    assert r.status_code == 200 and r.json()["postedDate"] == date.today().isoformat()  # future postedDate pulled to today

    assert (await client.post("/jobs/job_x/publish")).status_code == 404
