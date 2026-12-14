from datetime import date, timedelta


# ---- org ------------------------------------------------------------------
async def test_department_team_crud_and_pagination(client, make):
    dep = await make.department("Engineering")
    assert dep["head"] is None and dep["headId"] is None
    for i in range(3):
        await make.team(dep["id"], f"Team {i}")

    r = await client.get("/teams", params={"departmentId": dep["id"], "pageSize": 2, "sort": "name"})
    body = r.json()
    assert body["meta"] == {"page": 1, "pageSize": 2, "total": 3}
    assert [t["name"] for t in body["data"]] == ["Team 0", "Team 1"]
    assert body["data"][0]["department"] == {"id": dep["id"], "name": "Engineering"}

    r = await client.patch(f"/departments/{dep['id']}", json={"name": "Eng"})
    assert r.json()["name"] == "Eng"

    r = await client.get("/departments", params={"search": "eng"})
    assert r.json()["meta"]["total"] == 1


async def test_bad_reference_is_422_with_field(client):
    r = await client.post("/teams", json={"name": "X", "departmentId": "dep_missing"})
    assert r.status_code == 422
    assert "departmentId" in r.json()["error"]["fields"]


async def test_cannot_delete_department_in_use(client, make):
    emp = await make.employee()
    r = await client.delete(f"/departments/{emp['departmentId']}")
    assert r.status_code == 409


# ---- employees ------------------------------------------------------------
async def test_employee_create_returns_refs_and_defaults(client, make):
    mgr = await make.employee(firstName="Boss")
    emp = await make.employee(managerId=mgr["id"], status="probation")
    assert emp["id"].startswith("emp_")
    assert emp["department"]["id"] == emp["departmentId"]
    assert emp["team"]["id"] == emp["teamId"]
    assert emp["manager"] == {"id": mgr["id"], "name": mgr["firstName"] + " " + mgr["lastName"]}
    assert emp["probation"]["isOnProbation"] is True
    assert emp["skillIds"] == [] and emp["emergencyContacts"] == []
    assert emp["createdAt"] and emp["updatedAt"]


async def test_employee_validation_and_conflicts(client, make):
    emp = await make.employee()
    r = await client.post(
        "/employees",
        json={
            "employeeCode": emp["employeeCode"],
            "firstName": "A",
            "lastName": "B",
            "email": "other@example.com",
            "title": "t",
            "role": "r",
            "departmentId": emp["departmentId"],
            "teamId": emp["teamId"],
            "joinDate": "2024-01-01",
            "managerId": "emp_missing",
            "skillIds": ["skl_missing"],
        },
    )
    assert r.status_code == 422
    assert {"managerId", "skillIds"} <= set(r.json()["error"]["fields"])

    r = await client.patch(f"/employees/{emp['id']}", json={"managerId": emp["id"]})
    assert r.status_code == 422
    r = await client.patch(f"/employees/{emp['id']}", json={"title": None})
    assert r.status_code == 422


async def test_employee_list_filters_search_sort(client, make):
    dep = await make.department("Ops")
    team = await make.team(dep["id"])
    a = await make.employee(dep, team, firstName="Zed", joinDate="2023-01-01")
    b = await make.employee(dep, team, firstName="Amy", joinDate="2024-06-01")
    await make.employee()  # different department

    r = await client.get("/employees", params={"departmentId": dep["id"], "sort": "-joinDate"})
    assert [e["id"] for e in r.json()["data"]] == [b["id"], a["id"]]
    assert r.json()["meta"]["total"] == 2

    r = await client.get("/employees", params={"search": "zed"})
    assert [e["id"] for e in r.json()["data"]] == [a["id"]]
    r = await client.get("/employees", params={"status": "inactive"})
    assert r.json()["meta"]["total"] == 0


async def test_employee_patch_and_soft_delete(client, make):
    emp = await make.employee()
    r = await client.patch(f"/employees/{emp['id']}", json={"title": "Staff Engineer", "city": "Pune"})
    assert r.status_code == 200
    assert r.json()["title"] == "Staff Engineer" and r.json()["city"] == "Pune"
    assert r.json()["updatedAt"] >= emp["updatedAt"]

    assert (await client.delete(f"/employees/{emp['id']}")).status_code == 204
    r = await client.get(f"/employees/{emp['id']}")
    assert r.status_code == 200 and r.json()["status"] == "inactive"


async def test_skill_ids_roundtrip(client, make, engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.models import Skill

    async with async_sessionmaker(engine)() as s:
        s.add(Skill(id="skl_py", name="Python"))
        s.add(Skill(id="skl_go", name="Go"))
        await s.commit()
    emp = await make.employee(skillIds=["skl_py"])
    assert emp["skills"] == [{"id": "skl_py", "name": "Python"}]
    r = await client.patch(f"/employees/{emp['id']}", json={"skillIds": ["skl_go", "skl_py"]})
    assert sorted(r.json()["skillIds"]) == ["skl_go", "skl_py"]


# ---- birthdays --------------------------------------------------------------
async def test_birthdays_window(client, make):
    today = date.today()
    soon = today + timedelta(days=5)
    far = today + timedelta(days=100)
    a = await make.employee(birthday=soon.replace(year=1990).isoformat())
    await make.employee(birthday=far.replace(year=1990).isoformat())
    await make.employee()  # no birthday
    r = await client.get("/employees/birthdays", params={"days": 30})
    assert r.status_code == 200
    assert [b["id"] for b in r.json()] == [a["id"]]
    assert set(r.json()[0]) == {"id", "name", "birthday", "departmentId"}


# ---- nested -----------------------------------------------------------------
async def test_emergency_contacts_crud(client, make):
    emp = await make.employee()
    base = f"/employees/{emp['id']}/emergency-contacts"
    r = await client.post(base, json={"name": "Sam", "relationship": "Spouse", "phone": "123"})
    assert r.status_code == 201
    c = r.json()
    assert c["employeeId"] == emp["id"] and c["relationship"] == "Spouse"

    r = await client.patch(f"{base}/{c['id']}", json={"phone": "999"})
    assert r.json()["phone"] == "999"
    assert len((await client.get(base)).json()) == 1
    assert (await client.get(f"/employees/{emp['id']}")).json()["emergencyContacts"][0]["phone"] == "999"

    # contact id must belong to this employee
    other = await make.employee()
    assert (await client.patch(f"/employees/{other['id']}/emergency-contacts/{c['id']}", json={})).status_code == 404

    assert (await client.delete(f"{base}/{c['id']}")).status_code == 204
    assert (await client.get(base)).json() == []


async def test_employment_history_crud(client, make):
    emp = await make.employee()
    base = f"/employees/{emp['id']}/employment-history"
    r = await client.post(
        base,
        json={"title": "Junior", "departmentId": emp["departmentId"], "startDate": "2022-01-01", "type": "promotion"},
    )
    assert r.status_code == 201
    rec = r.json()
    assert rec["department"]["id"] == emp["departmentId"]
    r = await client.patch(f"{base}/{rec['id']}", json={"endDate": "2023-01-01"})
    assert r.json()["endDate"] == "2023-01-01"
    assert (await client.post(base, json={"title": "x", "departmentId": "dep_nope", "startDate": "2022-01-01", "type": "t"})).status_code == 422
    assert (await client.delete(f"{base}/{rec['id']}")).status_code == 204


async def test_onboarding_and_offboarding(client, make):
    emp = await make.employee()
    boss = await make.employee()
    r = await client.post(
        f"/employees/{emp['id']}/onboarding-tasks",
        json={"title": "Laptop", "category": "IT", "assigneeId": boss["id"]},
    )
    task = r.json()
    assert task["completed"] is False and task["assignee"]["id"] == boss["id"]
    r = await client.patch(f"/employees/{emp['id']}/onboarding-tasks/{task['id']}", json={"completed": True})
    assert r.json()["completed"] is True

    r = await client.post(
        f"/employees/{emp['id']}/offboarding-steps", json={"title": "Return laptop", "ownerId": boss["id"]}
    )
    step = r.json()
    assert step["status"] == "pending" and step["owner"]["id"] == boss["id"]
    r = await client.patch(f"/employees/{emp['id']}/offboarding-steps/{step['id']}", json={"status": "in-progress"})
    assert r.json()["status"] == "in-progress"
    r = await client.patch(f"/employees/{emp['id']}/offboarding-steps/{step['id']}", json={"status": "bogus"})
    assert r.status_code == 422

    full = (await client.get(f"/employees/{emp['id']}")).json()
    assert full["onboardingTasks"][0]["completed"] is True
    assert full["offboardingSteps"][0]["status"] == "in-progress"


async def test_permissions_put_upserts(client, make):
    emp = await make.employee()
    url = f"/employees/{emp['id']}/permissions"
    r = await client.put(url, json=[{"name": "VPN", "granted": True}, {"name": "Admin", "granted": False}])
    assert r.status_code == 200
    perms = {p["name"]: p for p in r.json()}
    assert perms["VPN"]["granted"] is True

    r = await client.put(url, json=[{"id": perms["Admin"]["id"], "granted": True}])
    by_name = {p["name"]: p["granted"] for p in r.json()}
    assert by_name == {"VPN": True, "Admin": True}

    assert (await client.put(url, json=[{"granted": True}])).status_code == 422


async def test_probation_put(client, make):
    emp = await make.employee()
    r = await client.put(
        f"/employees/{emp['id']}/probation",
        json={"isOnProbation": True, "startDate": "2024-01-15", "endDate": "2024-07-15", "status": "ongoing"},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "ongoing" and r.json()["employeeId"] == emp["id"]
    assert (await client.get(f"/employees/{emp['id']}")).json()["probation"]["endDate"] == "2024-07-15"


# ---- documents --------------------------------------------------------------
async def test_document_upload_download_delete(client, make):
    emp = await make.employee()
    r = await client.post(
        f"/employees/{emp['id']}/documents",
        data={"type": "Contract"},
        files={"file": ("contract.pdf", b"%PDF-1.4 hello", "application/pdf")},
    )
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["name"] == "contract.pdf" and doc["sizeBytes"] == 14 and doc["type"] == "Contract"
    assert doc["employee"]["id"] == emp["id"]
    assert doc["uploadedBy"] == {"id": "usr_superadmin", "name": "Super Admin"}
    assert doc["url"].endswith(f"/employees/{emp['id']}/documents/{doc['id']}")

    r = await client.get(f"/employees/{emp['id']}/documents/{doc['id']}")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 hello"

    assert (await client.delete(f"/employees/{emp['id']}/documents/{doc['id']}")).status_code == 204
    assert (await client.get(f"/employees/{emp['id']}/documents/{doc['id']}")).status_code == 404


async def test_documents_grouped_filters_and_meta(client, make):
    dep = await make.department("Legal")
    team = await make.team(dep["id"])
    a = await make.employee(dep, team, firstName="Anna")
    b = await make.employee(dep, team, firstName="Bob")
    await client.post(
        f"/employees/{a['id']}/documents",
        data={"type": "ID Proof"},
        files={"file": ("id.png", b"x", "image/png")},
    )

    r = await client.get("/documents", params={"departmentId": dep["id"]})
    body = r.json()
    assert body["meta"] == {"totalDocuments": 1, "employees": 2, "withDocuments": 1, "withoutDocuments": 1}
    assert [g["employeeId"] for g in body["data"]] == [a["id"], b["id"]]
    assert body["data"][0]["employee"]["department"]["name"] == "Legal"
    assert len(body["data"][0]["documents"]) == 1

    r = await client.get("/documents", params={"departmentId": dep["id"], "coverage": "missing"})
    assert [g["employeeId"] for g in r.json()["data"]] == [b["id"]]
    r = await client.get("/documents", params={"departmentId": dep["id"], "type": "Contract", "coverage": "has"})
    assert r.json()["data"] == []
    assert (await client.get("/documents", params={"coverage": "bogus"})).status_code == 422

    types = (await client.get("/documents/types")).json()
    assert "ID Proof" in types and types == sorted(types)


# ---- onboarding / offboarding: full edit + delete ------------------------------
async def test_onboarding_task_full_edit_and_delete(client, make):
    emp, boss = await make.employee(), await make.employee()
    base = f"/employees/{emp['id']}/onboarding-tasks"
    t = (await client.post(base, json={"title": "Laptop", "category": "IT"})).json()

    # the old {completed} body still works
    assert (await client.patch(f"{base}/{t['id']}", json={"completed": True})).json()["completed"] is True

    r = await client.patch(
        f"{base}/{t['id']}",
        json={"title": "Laptop + dock", "category": "Hardware", "dueDate": "2030-01-05", "assigneeId": boss["id"]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Laptop + dock" and body["category"] == "Hardware"
    assert body["dueDate"] == "2030-01-05" and body["assignee"]["id"] == boss["id"]
    assert body["completed"] is True  # untouched fields stay

    r = await client.patch(f"{base}/{t['id']}", json={"assigneeId": None, "dueDate": None})
    assert r.json()["assignee"] is None and r.json()["dueDate"] is None
    assert (await client.patch(f"{base}/{t['id']}", json={"title": None})).status_code == 422
    assert (await client.patch(f"{base}/{t['id']}", json={"assigneeId": "emp_x"})).status_code == 422

    other = await make.employee()
    assert (await client.delete(f"/employees/{other['id']}/onboarding-tasks/{t['id']}")).status_code == 404
    assert (await client.delete(f"{base}/{t['id']}")).status_code == 204
    assert (await client.get(f"/employees/{emp['id']}")).json()["onboardingTasks"] == []
    assert (await client.delete(f"{base}/{t['id']}")).status_code == 404


async def test_offboarding_step_full_edit_and_delete(client, make):
    emp, boss, other = await make.employee(), await make.employee(), await make.employee()
    base = f"/employees/{emp['id']}/offboarding-steps"
    s = (await client.post(base, json={"title": "Exit interview", "ownerId": boss["id"]})).json()

    r = await client.patch(
        f"{base}/{s['id']}",
        json={"title": "Exit interview (HR)", "description": "30 min", "ownerId": other["id"], "status": "in-progress"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["owner"]["id"] == other["id"] and r.json()["status"] == "in-progress"
    assert r.json()["description"] == "30 min"
    assert (await client.patch(f"{base}/{s['id']}", json={"status": "completed"})).json()["status"] == "completed"
    assert (await client.patch(f"{base}/{s['id']}", json={"ownerId": None})).status_code == 422
    assert (await client.patch(f"{base}/{s['id']}", json={"ownerId": "emp_x"})).status_code == 422

    assert (await client.delete(f"{base}/{s['id']}")).status_code == 204
    assert (await client.get(f"/employees/{emp['id']}")).json()["offboardingSteps"] == []
    assert (await client.delete(f"{base}/{s['id']}")).status_code == 404
