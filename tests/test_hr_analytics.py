from datetime import date, timedelta

PW = "Passw0rd!x"
TODAY = date.today()


def d(days):
    return (TODAY + timedelta(days=days)).isoformat()


async def deactivate(client, emp, exit_date=None):
    body = {"status": "inactive", **({"exitDate": exit_date} if exit_date else {})}
    r = await client.patch(f"/employees/{emp['id']}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


# ---- exit_date on employees -------------------------------------------------------------------
async def test_exit_date_set_and_cleared(client, make):
    e = await make.employee(joinDate="2020-01-01")
    assert e["exitDate"] is None
    r = await client.patch(f"/employees/{e['id']}", json={"status": "inactive"})
    assert r.json()["exitDate"] == TODAY.isoformat()
    r = await client.patch(f"/employees/{e['id']}", json={"status": "active"})
    assert r.json()["exitDate"] is None  # reactivated
    r = await client.patch(f"/employees/{e['id']}", json={"status": "inactive", "exitDate": "2023-05-05"})
    assert r.json()["exitDate"] == "2023-05-05"  # explicit date wins
    f = await make.employee(joinDate="2020-01-01")
    assert (await client.delete(f"/employees/{f['id']}")).status_code == 204
    assert (await client.get(f"/employees/{f['id']}")).json()["exitDate"] == TODAY.isoformat()


async def test_exit_date_validation(client, make):
    e = await make.employee(joinDate="2024-01-15")
    r = await client.patch(f"/employees/{e['id']}", json={"exitDate": "2023-01-01"})
    assert r.status_code == 422 and "exitDate" in r.json()["error"]["fields"]
    r = await client.patch(f"/employees/{e['id']}", json={"joinDate": "2030-01-01", "status": "inactive"})
    assert r.status_code == 422  # auto exit date (today) would precede the new join date


# ---- headcount trend ----------------------------------------------------------------------------
async def test_headcount_trend(client, make):
    dep = await make.department("HRD")
    await make.employee(dep=dep, joinDate="2020-01-01")                      # present throughout
    await make.employee(dep=dep, joinDate="2020-01-01")                      # leaves in Mar 2024
    await make.employee(dep=dep, joinDate="2024-02-10")                      # joins Feb 2024
    await make.employee(dep=dep, joinDate="2024-02-20")                      # joins and leaves in Feb
    emps = (await client.get("/employees", params={"departmentId": dep["id"], "sort": "joinDate"})).json()["data"]
    await deactivate(client, emps[1], "2024-03-15")
    await deactivate(client, emps[3], "2024-02-25")
    r = await client.get("/analytics/hr/headcount-trend",
                         params={"departmentId": dep["id"], "dateFrom": "2024-01-01", "dateTo": "2024-04-30"})
    assert r.status_code == 200, r.text
    b = r.json()
    assert [m["month"] for m in b["months"]] == ["2024-01", "2024-02", "2024-03", "2024-04"]
    rows = {m["month"]: m for m in b["months"]}
    assert rows["2024-01"] == {"month": "2024-01", "opening": 2, "joiners": 0, "leavers": 0, "closing": 2}
    assert (rows["2024-02"]["opening"], rows["2024-02"]["joiners"], rows["2024-02"]["leavers"],
            rows["2024-02"]["closing"]) == (2, 2, 1, 3)
    assert (rows["2024-03"]["opening"], rows["2024-03"]["leavers"], rows["2024-03"]["closing"]) == (3, 1, 2)
    assert rows["2024-04"]["opening"] == rows["2024-04"]["closing"] == 2
    assert b["summary"] == {"opening": 2, "joiners": 2, "leavers": 2, "closing": 2, "netChange": 0}
    assert b["dateFrom"] == "2024-01-01" and b["dateTo"] == "2024-04-30"


async def test_headcount_trend_defaults_and_errors(client, make):
    r = await client.get("/analytics/hr/headcount-trend")
    b = r.json()
    assert r.status_code == 200 and len(b["months"]) == 12 and b["months"][-1]["month"] == TODAY.strftime("%Y-%m")
    assert all(m["closing"] == 0 for m in b["months"])
    r = await client.get("/analytics/hr/headcount-trend", params={"dateFrom": "2015-01-01"})
    assert r.status_code == 422 and "dateFrom" in r.json()["error"]["fields"]
    r = await client.get("/analytics/hr/headcount-trend", params={"dateFrom": "2024-02-01", "dateTo": "2024-01-01"})
    assert r.status_code == 422
    assert (await client.get("/analytics/hr/headcount-trend", params={"departmentId": "dep_x"})).status_code == 404
    assert (await client.get("/analytics/hr/headcount-trend", params={"teamId": "team_x"})).status_code == 404
    assert (await client.get("/analytics/hr/headcount-trend", params={"employmentType": "bogus"})).status_code == 422


async def test_inactive_without_exit_date_falls_back_to_last_update(client, make):
    e = await make.employee(joinDate="2020-01-01")
    # simulate a record deactivated before exit dates existed: clear the exit date explicitly
    r = await client.patch(f"/employees/{e['id']}", json={"status": "inactive", "exitDate": None})
    assert r.json()["exitDate"] is None
    r = await client.get("/analytics/hr/attrition", params={"departmentId": e["departmentId"]})
    assert r.json()["leavers"] == 1  # dated by updated_at (today)


# ---- attrition ----------------------------------------------------------------------------------
async def test_attrition(client, make):
    dep_a, dep_b = await make.department("AttrA"), await make.department("AttrB")
    stay = [await make.employee(dep=dep_a, joinDate="2015-01-01") for _ in range(2)]
    a_leave = await make.employee(dep=dep_a, joinDate="2023-06-01")   # tenure ~0.6y at exit
    b_leave1 = await make.employee(dep=dep_b, joinDate="2018-01-01")  # ~6y
    b_leave2 = await make.employee(dep=dep_b, joinDate="2021-01-01")  # ~3y
    await make.employee(dep=dep_b, joinDate="2015-01-01")
    old = await make.employee(dep=dep_b, joinDate="2015-01-01")       # left before the window
    await deactivate(client, a_leave, "2024-03-01")
    await deactivate(client, b_leave1, "2024-06-30")
    await deactivate(client, b_leave2, "2024-09-30")
    await deactivate(client, old, "2023-01-01")
    assert stay
    r = await client.get("/analytics/hr/attrition", params={"dateFrom": "2024-01-01", "dateTo": "2024-12-31"})
    assert r.status_code == 200, r.text
    b = r.json()
    # opening (31 Dec 2023): 2 stay + a_leave + 2 b_leave + 1 b_stay = 6 ; closing: 3
    assert (b["openingHeadcount"], b["closingHeadcount"], b["averageHeadcount"]) == (6, 3, 4.5)
    assert b["leavers"] == 3 and b["attritionRate"] == round(3 / 4.5, 4)
    assert b["annualizedRate"] == round(3 / 4.5 * 365 / 366, 4)
    bands = {x["band"]: x["leavers"] for x in b["byTenure"]}
    assert bands == {"<1y": 1, "1-2y": 0, "2-5y": 1, "5y+": 1}
    assert b["byTenure"][0]["share"] == 0.3333
    assert b["avgTenureAtExitYears"] == 3.7  # (0.75 + 6.5 + 3.75) / 3
    depts = {x["department"]["name"]: x for x in b["byDepartment"]}
    assert depts["AttrA"]["leavers"] == 1 and depts["AttrA"]["averageHeadcount"] == 2.5
    assert depts["AttrB"]["leavers"] == 2 and depts["AttrB"]["attritionRate"] == 1.0  # 2 leavers / avg 2
    assert b["byDepartment"][0]["department"]["name"] == "AttrB"  # most leavers first
    # filter + empty
    r = await client.get("/analytics/hr/attrition", params={
        "dateFrom": "2024-01-01", "dateTo": "2024-12-31", "departmentId": dep_a["id"]})
    assert r.json()["leavers"] == 1 and [x["department"]["name"] for x in r.json()["byDepartment"]] == ["AttrA"]
    r = await client.get("/analytics/hr/attrition", params={"dateFrom": "2000-01-01", "dateTo": "2000-12-31"})
    j = r.json()
    assert j["leavers"] == 0 and j["attritionRate"] is None and j["avgTenureAtExitYears"] is None
    assert all(x["share"] is None for x in j["byTenure"])


# ---- workforce mix -----------------------------------------------------------------------------
async def test_workforce_mix(client, make):
    dep_a, dep_b = await make.department("MixA"), await make.department("MixB")
    await make.employee(dep=dep_a, location="Pune", employmentType="full-time", workMode="office", gender="F", experience=0.5)
    await make.employee(dep=dep_a, location="pune ", employmentType="full-time", workMode="remote", gender="M", experience=4)
    await make.employee(dep=dep_b, location="", employmentType="contract", experience=12)
    gone = await make.employee(dep=dep_b, location="Delhi")
    await deactivate(client, gone)
    r = await client.get("/analytics/hr/workforce-mix")
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["total"] == 3  # inactive excluded
    assert {(x["label"], x["count"]) for x in b["byDepartment"]} == {("MixA", 2), ("MixB", 1)}
    assert b["byDepartment"][0]["id"] == dep_a["id"] and b["byDepartment"][0]["share"] == 0.6667
    loc = {x["label"]: x["count"] for x in b["byLocation"]}
    assert loc == {"Pune": 1, "pune": 1, "Unspecified": 1}
    assert {x["label"]: x["count"] for x in b["byEmploymentType"]} == {"full-time": 2, "contract": 1}
    assert {x["label"]: x["count"] for x in b["byWorkMode"]} == {"office": 1, "remote": 1, "Unspecified": 1}
    assert {x["label"]: x["count"] for x in b["byGender"]} == {"F": 1, "M": 1, "Unspecified": 1}
    assert [x["label"] for x in b["byExperience"]] == ["<1 yr", "3-5 yrs", "10+ yrs"]
    r = await client.get("/analytics/hr/workforce-mix", params={"employmentType": "contract"})
    assert r.json()["total"] == 1
    r = await client.get("/analytics/hr/workforce-mix", params={"location": "PUNE"})
    assert r.json()["total"] == 1  # exact (case-insensitive) match; "pune " has a trailing space


async def test_workforce_mix_empty(client):
    b = (await client.get("/analytics/hr/workforce-mix")).json()
    assert b["total"] == 0 and b["byDepartment"] == [] and b["byExperience"] == []


# ---- onboarding / offboarding ----------------------------------------------------------------------
async def test_onboarding_progress(client, make):
    dep = await make.department("OnbD")
    boss = await make.employee(dep=dep)
    a = await make.employee(dep=dep, status="onboarding", firstName="Zed")
    b = await make.employee(dep=dep, status="onboarding", firstName="Amy")
    c = await make.employee(dep=dep, status="offboarding", firstName="Bob")
    await make.employee(dep=dep, status="active")  # not in the report

    async def task(emp, title, completed=False, due=None):
        body = {"title": title, "completed": completed, **({"dueDate": due} if due else {})}
        r = await client.post(f"/employees/{emp['id']}/onboarding-tasks", json=body)
        assert r.status_code == 201, r.text

    await task(a, "t1", True)
    await task(a, "t2", False, d(-3))   # overdue
    await task(a, "t3", False, d(5))    # not due yet
    await task(a, "t4", False)          # no due date: never overdue
    await task(b, "t5", True)
    for title, st in (("s1", "completed"), ("s2", "in-progress"), ("s3", "pending")):
        r = await client.post(f"/employees/{c['id']}/offboarding-steps",
                              json={"title": title, "ownerId": boss["id"], "status": st})
        assert r.status_code == 201, r.text
    r = await client.get("/analytics/hr/onboarding", params={"departmentId": dep["id"]})
    assert r.status_code == 200, r.text
    body = r.json()
    rows = {x["employee"]["id"]: x for x in body["data"]}
    assert set(rows) == {a["id"], b["id"], c["id"]}
    assert body["data"][0]["employee"]["id"] == a["id"]  # default sort: most overdue first
    ra = rows[a["id"]]
    assert (ra["tasksTotal"], ra["tasksCompleted"], ra["tasksOverdue"], ra["progress"]) == (4, 1, 1, 0.25)
    assert rows[b["id"]]["progress"] == 1.0
    rc = rows[c["id"]]
    assert (rc["status"], rc["stepsTotal"], rc["stepsCompleted"], rc["stepsInProgress"], rc["stepsPending"]) == (
        "offboarding", 3, 1, 1, 1)
    assert rc["progress"] is None and rc["department"]["name"] == "OnbD"
    assert body["summary"] == {"onboardingEmployees": 2, "offboardingEmployees": 1, "tasksTotal": 5,
                               "tasksCompleted": 2, "tasksOverdue": 1, "stepsTotal": 3, "stepsCompleted": 1}
    r = await client.get("/analytics/hr/onboarding", params={"departmentId": dep["id"], "status": "offboarding"})
    assert [x["employee"]["id"] for x in r.json()["data"]] == [c["id"]]
    r = await client.get("/analytics/hr/onboarding", params={
        "departmentId": dep["id"], "sort": "employeeName", "pageSize": 1, "page": 2})
    assert r.json()["data"][0]["employee"]["name"].startswith("Bob") and r.json()["meta"]["total"] == 3
    assert r.json()["summary"]["tasksTotal"] == 5  # summary spans all pages
    r = await client.get("/analytics/hr/onboarding", params={"departmentId": dep["id"], "search": "amy"})
    assert [x["employee"]["id"] for x in r.json()["data"]] == [b["id"]]
    assert (await client.get("/analytics/hr/onboarding", params={"status": "active"})).status_code == 422


# ---- probation -------------------------------------------------------------------------------------
async def test_probation_tracker(client, make):
    dep = await make.department("ProbD")

    async def prob(name, status, start, end, review, flag=True):
        e = await make.employee(dep=dep, firstName=name)
        r = await client.put(f"/employees/{e['id']}/probation", json={
            "isOnProbation": flag, "startDate": start, "endDate": end, "reviewDate": review, "status": status})
        assert r.status_code == 200, r.text
        return e

    soon = await prob("Soon", "ongoing", d(-80), d(10), d(5))
    late = await prob("Late", "ongoing", d(-120), d(-5), d(-10))     # end + review overdue
    ext = await prob("Ext", "extended", d(-100), d(60), d(-1))      # review overdue only
    conf = await prob("Conf", "confirmed", d(-100), d(-20), d(-30))  # confirmed: never flagged
    await prob("Off", "ongoing", d(-10), d(80), d(40), flag=False)    # not on probation
    await make.employee(dep=dep)                                      # no probation at all
    r = await client.get("/analytics/hr/probation", params={"departmentId": dep["id"]})
    assert r.status_code == 200, r.text
    b = r.json()
    assert [x["employee"]["id"] for x in b["data"]] == [conf["id"], late["id"], soon["id"], ext["id"]]  # by endDate
    rows = {x["employee"]["id"]: x for x in b["data"]}
    assert (rows[soon["id"]]["endingSoon"], rows[soon["id"]]["daysToEnd"]) == (True, 10)
    assert (rows[late["id"]]["endOverdue"], rows[late["id"]]["reviewOverdue"], rows[late["id"]]["daysToEnd"]) == (
        True, True, -5)
    assert (rows[ext["id"]]["reviewOverdue"], rows[ext["id"]]["endingSoon"]) == (True, False)
    assert not any((rows[conf["id"]]["endingSoon"], rows[conf["id"]]["reviewOverdue"], rows[conf["id"]]["endOverdue"]))
    assert b["summary"] == {"total": 4, "ongoing": 2, "confirmed": 1, "extended": 1, "endingSoon": 1,
                            "reviewOverdue": 2, "endOverdue": 1, "windowDays": 30}
    r = await client.get("/analytics/hr/probation", params={"departmentId": dep["id"], "windowDays": 90})
    assert r.json()["summary"]["endingSoon"] == 2 and r.json()["summary"]["windowDays"] == 90
    r = await client.get("/analytics/hr/probation", params={"departmentId": dep["id"], "status": "extended"})
    assert [x["employee"]["id"] for x in r.json()["data"]] == [ext["id"]] and r.json()["summary"]["total"] == 1
    r = await client.get("/analytics/hr/probation", params={"departmentId": dep["id"], "sort": "-endDate", "pageSize": 1})
    assert r.json()["data"][0]["employee"]["id"] == ext["id"] and r.json()["meta"]["total"] == 4
    assert (await client.get("/analytics/hr/probation", params={"windowDays": 0})).status_code == 422
    assert (await client.get("/analytics/hr/probation", params={"status": "nope"})).status_code == 422


async def test_probation_excludes_inactive(client, make):
    e = await make.employee()
    await client.put(f"/employees/{e['id']}/probation", json={"isOnProbation": True, "status": "ongoing"})
    assert (await client.get("/analytics/hr/probation")).json()["summary"]["total"] == 1
    await deactivate(client, e)
    assert (await client.get("/analytics/hr/probation")).json()["summary"]["total"] == 0


# ---- permissions -----------------------------------------------------------------------------------
HR_REPORTS = [f"/analytics/hr/{p}" for p in ("headcount-trend", "attrition", "workforce-mix", "onboarding", "probation")]


async def test_hr_analytics_permissions(client, anon, login):
    for p in HR_REPORTS:
        assert (await anon.get(p)).status_code == 401

    async def user_with(perms, username):
        role = (await client.post("/roles", json={"name": f"R-{username}", "permissions": perms})).json()
        await client.post("/users", json={"username": username, "name": "U", "roleId": role["id"],
                                          "password": PW, "mustChangePassword": False})
        return await login(username, PW)

    no = await user_with(["employees:view"], "nohr")
    for p in HR_REPORTS:
        r = await client.get(p, headers=no)
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    yes = await user_with(["analytics:view"], "withhr")
    for p in HR_REPORTS:
        assert (await client.get(p, headers=yes)).status_code == 200
