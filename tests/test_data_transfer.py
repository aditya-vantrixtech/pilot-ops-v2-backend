import csv
import io
from datetime import date

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Asset


def _rows(resp) -> list[dict]:
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/csv")
    assert resp.content.startswith(b"\xef\xbb\xbf")  # BOM for Excel
    return list(csv.DictReader(io.StringIO(resp.content.decode("utf-8-sig"))))


def _upload(text: str | bytes, name="data.csv"):
    data = text.encode("utf-8") if isinstance(text, str) else text
    return {"file": (name, data, "text/csv")}


async def _skill(client, name, **kw):
    r = await client.post("/skills", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


# ---- export ---------------------------------------------------------------------
async def test_export_employees_filters_refs_and_headers(client, make):
    py = await _skill(client, "Python")
    dep = await make.department("Engineering")
    team = await make.team(dep["id"], "Platform")
    boss = await make.employee(dep, team, firstName="Boss", employeeCode="E-1")
    a = await make.employee(dep, team, firstName="Ann", managerId=boss["id"], skillIds=[py["id"]], city="Pune")
    await make.employee()  # other department

    resp = await client.get("/employees/export", params={"departmentId": dep["id"], "sort": "firstName"})
    assert resp.headers["content-disposition"].startswith('attachment; filename="employees-')
    rows = _rows(resp)
    assert [r["First Name"] for r in rows] == ["Ann", "Boss"]
    ann = rows[0]
    assert ann["Department"] == "Engineering" and ann["Team"] == "Platform" and ann["Skills"] == "Python"
    assert ann["Manager"].startswith("Boss") and ann["City"] == "Pune"
    assert ann["Employee Code"] == a["employeeCode"] and ann["Join Date"] == "2024-01-15"
    assert list(rows[0])[:3] == ["Employee Code", "First Name", "Last Name"]

    assert len(_rows(await client.get("/employees/export", params={"search": "ann"}))) == 1
    assert len(_rows(await client.get("/employees/export"))) == 3  # route is not shadowed by /employees/{id}


async def test_export_neutralises_formulas_but_import_restores_them(client):
    await _skill(client, "=HYPERLINK(\"http://evil\")", description="+1 more")
    rows = _rows(await client.get("/skills/export"))
    assert rows[0]["Name"].startswith("'=") and rows[0]["Description"] == "'+1 more"


async def test_export_pages_through_all_rows(client, engine):
    async with async_sessionmaker(engine)() as s:
        s.add_all(
            Asset(
                name=f"A{i:03}", serial_number=f"SN-{i:03}", category="Laptop", status="Available",
                purchase_date=date(2024, 1, 1), warranty_expiry=date(2027, 1, 1),
            )
            for i in range(230)
        )
        await s.commit()
    rows = _rows(await client.get("/assets/export", params={"sort": "name"}))
    assert len(rows) == 230  # more than one 200-row page
    assert [r["Name"] for r in rows] == [f"A{i:03}" for i in range(230)]
    assert len({r["Serial Number"] for r in rows}) == 230  # no duplicates across pages


async def test_export_other_resources_smoke(client, make):
    dep = await make.department("Ops")
    rec = await make.employee(dep)
    acme = (await client.post("/clients", json={"name": "Acme", "locations": ["Pune", "Delhi"]})).json()
    job = (await client.post("/jobs", json={"title": "Dev", "clientId": acme["id"], "departmentId": dep["id"]})).json()
    cand = (await client.post("/candidates", json={"firstName": "Cy", "email": "cy@x.io", "jobId": job["id"], "recruiterId": rec["id"], "currentCTC": 10})).json()
    t = (await client.post("/tickets", json={"subject": "Printer", "type": "Hardware", "priority": "Low", "employeeId": rec["id"], "departmentId": dep["id"]})).json()
    await client.post("/assets", json={"name": "Mac", "serialNumber": "S1", "category": "Laptop", "purchaseDate": "2024-01-01", "warrantyExpiry": "2027-01-01", "assignedToId": rec["id"]})

    c = _rows(await client.get("/candidates/export"))[0]
    assert c["Job"] == "Dev" and c["Current CTC"] == "10.0" and c["Recruiter"] == rec["firstName"] + " " + rec["lastName"]
    assert _rows(await client.get("/candidates/export", params={"status": "Joined"})) == []
    j = _rows(await client.get("/jobs/export"))[0]
    assert j["Client"] == "Acme" and j["Applicants"] == "1" and j["Status"] == "Open"
    tk = _rows(await client.get("/tickets/export", params={"slaStatus": "Within SLA"}))[0]
    assert tk["Ticket ID"] == t["id"] and tk["Requester"].startswith(rec["firstName"]) and tk["SLA Status"] == "Within SLA"
    assert _rows(await client.get("/tickets/export", params={"slaStatus": "Breached"})) == []
    assert (await client.get("/tickets/export", params={"slaStatus": "Nope"})).status_code == 422
    assert _rows(await client.get("/assets/export"))[0]["Assigned To"].startswith(rec["firstName"])
    cl = _rows(await client.get("/clients/export"))[0]
    assert cl["Locations"] == "Pune; Delhi" and cl["Jobs"] == "1" and cl["Candidates"] == "1"
    assert cand["id"]


# ---- import: employees ------------------------------------------------------------
EMP_HEADER = "Employee Code,First Name,Last Name,Email,Title,Role,Department,Team,Join Date,Manager,Skills,Status,Birthday\n"


async def _org(client, make):
    dep = await make.department("Engineering")
    await make.team(dep["id"], "Platform")
    await _skill(client, "Python")
    await _skill(client, "Go")
    return dep


async def test_import_employees_happy_path_with_manager_in_same_file(client, make):
    await _org(client, make)
    text = EMP_HEADER + (
        "E-100,Ann,Lee,ann@x.io,Dev,Engineer,engineering,PLATFORM,2024-02-01,Boss Man,Python; Go,Probation,1990-05-17\n"
        "E-101,Boss,Man,boss@x.io,Lead,Manager,Engineering,Platform,2020-01-01,,,,\n"
    )
    r = await client.post("/employees/import", files=_upload(text))
    assert r.status_code == 200, r.text
    assert r.json() == {"dryRun": False, "total": 2, "valid": 2, "created": 2, "errors": []}

    emps = {e["employeeCode"]: e for e in (await client.get("/employees")).json()["data"]}
    ann, boss = emps["E-100"], emps["E-101"]
    assert ann["manager"]["id"] == boss["id"]  # resolved to a row created in the same import
    assert sorted(s["name"] for s in ann["skills"]) == ["Go", "Python"]
    assert ann["status"] == "probation" and ann["probation"]["isOnProbation"] is True
    assert ann["birthday"] == "1990-05-17" and ann["department"]["name"] == "Engineering"
    assert boss["status"] == "active" and boss["manager"] is None and boss["employmentType"] == "full-time"


async def test_import_employees_resolves_existing_manager_by_code_email_or_name(client, make):
    dep = await _org(client, make)
    team = (await client.get("/teams")).json()["data"][0]
    boss = await make.employee(dep, team, employeeCode="B-1", email="b1@x.io", firstName="Bea", lastName="Boss")
    text = EMP_HEADER + (
        "E-1,A,One,a1@x.io,t,r,Engineering,Platform,2024-01-01,B-1,,,\n"
        "E-2,A,Two,a2@x.io,t,r,Engineering,Platform,2024-01-01,b1@x.io,,,\n"
        "E-3,A,Three,a3@x.io,t,r,Engineering,Platform,2024-01-01,Bea Boss,,,\n"
    )
    assert (await client.post("/employees/import", files=_upload(text))).json()["created"] == 3
    got = (await client.get("/employees", params={"managerId": boss["id"]})).json()
    assert got["meta"]["total"] == 3


async def test_import_dry_run_writes_nothing(client, make):
    await _org(client, make)
    text = EMP_HEADER + "E-1,A,One,a1@x.io,t,r,Engineering,Platform,2024-01-01,,,,\n"
    r = await client.post("/employees/import", params={"dryRun": "true"}, files=_upload(text))
    assert r.json() == {"dryRun": True, "total": 1, "valid": 1, "created": 0, "errors": []}
    assert (await client.get("/employees")).json()["meta"]["total"] == 0


async def test_import_employees_reports_every_problem_and_imports_nothing(client, make):
    dep = await _org(client, make)
    team = (await client.get("/teams")).json()["data"][0]
    await make.employee(dep, team, employeeCode="TAKEN", email="taken@x.io")
    text = EMP_HEADER + (
        "E-1,Good,Row,good@x.io,t,r,Engineering,Platform,2024-01-01,,,,\n"          # row 2 ok
        "TAKEN,Dup,Code,dup@x.io,t,r,Engineering,Platform,2024-01-01,,,,\n"         # row 3 code exists
        "E-3,Bad,Dept,bd@x.io,t,r,Nope,Platform,2024-01-01,,,,\n"                   # row 4 unknown department
        "E-4,Bad,Team,bt@x.io,t,r,Engineering,Ghost,2024-01-01,,,,\n"               # row 5 unknown team
        "E-5,Bad,Skill,bs@x.io,t,r,Engineering,Platform,2024-01-01,,Cobol,,\n"      # row 6 unknown skill
        "E-6,Bad,Date,bdate@x.io,t,r,Engineering,Platform,01/02/2024,,,,\n"         # row 7 bad date
        "E-7,Bad,Status,bst@x.io,t,r,Engineering,Platform,2024-01-01,,,Retired,\n"  # row 8 bad status
        "E-1,Dup,InFile,good@x.io,t,r,Engineering,Platform,2024-01-01,,,,\n"        # row 9 dup of row 2 (code+email)
        "E-9,No,Mgr,nm@x.io,t,r,Engineering,Platform,2024-01-01,Nobody,,,\n"        # row 10 manager not found
        ",Miss,Code,mc@x.io,t,r,Engineering,Platform,2024-01-01,,,,\n"              # row 11 missing code
    )
    r = await client.post("/employees/import", files=_upload(text))
    assert r.status_code == 200
    body = r.json()
    assert body["created"] == 0 and body["total"] == 10 and body["valid"] == 1  # only row 2 is clean
    by_row = {}
    for e in body["errors"]:
        by_row.setdefault(e["row"], []).append((e["field"], e["message"]))
    assert by_row[3][0][0] == "Employee Code" and "already exists" in by_row[3][0][1]
    assert by_row[4] == [("Department", "unknown department 'Nope'")]
    assert by_row[5] == [("Team", "no team 'Ghost' in department 'Engineering'")]
    assert by_row[6][0][0] == "Skills" and "Cobol" in by_row[6][0][1]
    assert by_row[7] == [("Join Date", "must be a date in YYYY-MM-DD format")]
    assert by_row[8][0][0] == "Status"
    assert {f for f, _ in by_row[9]} == {"Employee Code", "Email"} and "row 2" in by_row[9][0][1]
    assert by_row[10][0][0] == "Manager" and "Nobody" in by_row[10][0][1]
    assert by_row[11][0][0] == "Employee Code"
    assert 2 not in by_row
    assert (await client.get("/employees")).json()["meta"]["total"] == 1  # still just the pre-existing one


async def test_import_employee_manager_edge_cases(client, make):
    await _org(client, make)
    text = EMP_HEADER + (
        "E-1,Sam,Same,s1@x.io,t,r,Engineering,Platform,2024-01-01,E-1,,,\n"   # manages themselves
        "E-2,Sam,Same,s2@x.io,t,r,Engineering,Platform,2024-01-01,,,,\n"
        "E-3,X,Y,s3@x.io,t,r,Engineering,Platform,2024-01-01,Sam Same,,,\n"    # name matches two rows
    )
    body = (await client.post("/employees/import", files=_upload(text))).json()
    msgs = {e["row"]: e["message"] for e in body["errors"]}
    assert "own manager" in msgs[2] and "more than one" in msgs[4] and body["created"] == 0


async def test_import_file_level_errors(client, make):
    await _org(client, make)
    r = await client.post("/employees/import", files=_upload("Foo,Bar\n1,2\n"))
    assert r.status_code == 422 and "Employee Code" in r.json()["error"]["fields"]["file"]
    assert (await client.post("/employees/import", files=_upload(""))).status_code == 422
    assert (await client.post("/employees/import", files=_upload(b"\xff\xfe\x00bad"))).status_code == 422
    assert (await client.post("/employees/import")).status_code == 422  # no file
    just_header = await client.post("/employees/import", files=_upload(EMP_HEADER))
    assert just_header.json() == {"dryRun": False, "total": 0, "valid": 0, "created": 0, "errors": []}


async def test_import_accepts_bom_semicolons_blank_lines_and_odd_headers(client, make):
    await _org(client, make)
    text = "\ufeff" + (
        "employee code; FIRST  name;last name;Email;title;ROLE;department;team;join date\n"
        "\n"
        "E-1;Ann;Lee;ann@x.io;t;r;Engineering;Platform;2024-01-01\n"
        ";;;;;;;;\n"
    )
    r = await client.post("/employees/import", files=_upload(text))
    assert r.json()["created"] == 1 and r.json()["total"] == 1, r.text


async def test_employee_export_import_round_trip(client, make):
    py = await _skill(client, "Python")
    dep = await make.department("Engineering")
    team = await make.team(dep["id"], "Platform")
    boss = await make.employee(dep, team, firstName="Bea", lastName="Boss", employeeCode="B-1", email="b@x.io")
    await make.employee(
        dep, team, employeeCode="A-1", email="a@x.io", managerId=boss["id"], skillIds=[py["id"]],
        expertiseTags=["APIs", "SQL"], phone="+91 98765", currentSalary=1234.5, workMode="hybrid",
    )
    exported = (await client.get("/employees/export", params={"search": "a@x.io"})).content.decode("utf-8-sig")
    assert "'+91 98765" in exported  # formula guard on export
    clone = exported.replace("A-1", "A-2").replace("a@x.io", "a2@x.io")
    r = await client.post("/employees/import", files=_upload(clone))
    assert r.json()["created"] == 1, r.text
    new = (await client.get("/employees", params={"search": "a2@x.io"})).json()["data"][0]
    assert new["phone"] == "+91 98765"  # guard stripped on import
    assert new["manager"]["id"] == boss["id"] and [s["name"] for s in new["skills"]] == ["Python"]
    assert new["expertiseTags"] == ["APIs", "SQL"] and new["currentSalary"] == 1234.5 and new["workMode"] == "hybrid"


# ---- import: assets / skills / clients ------------------------------------------------
ASSET_HEADER = "Name,Serial Number,Category,Brand,Model,Status,Assigned To,Location,Purchase Date,Warranty Expiry\n"


async def test_import_assets(client, make):
    emp = await make.employee(email="holder@x.io")
    gone = await make.employee(email="gone@x.io")
    await client.delete(f"/employees/{gone['id']}")
    text = ASSET_HEADER + (
        "MacBook,SN-1,Laptop,Apple,M3,,holder@x.io,HQ,2024-01-01,2027-01-01\n"
        "Monitor,SN-2,Monitor,LG,,available,,HQ,2024-02-01,2026-02-01\n"
        "Old,SN-3,Laptop,,,retired,,,2020-01-01,2022-01-01\n"
    )
    r = await client.post("/assets/import", files=_upload(text))
    assert r.json()["created"] == 3, r.text
    assets = {a["serialNumber"]: a for a in (await client.get("/assets")).json()["data"]}
    assert assets["SN-1"]["status"] == "Assigned" and assets["SN-1"]["assignedTo"]["id"] == emp["id"]
    assert assets["SN-2"]["status"] == "Available" and assets["SN-3"]["status"] == "Retired"
    hist = (await client.get(f"/assets/{assets['SN-1']['id']}/history")).json()["data"]
    assert len(hist) == 1 and hist[0]["employeeId"] == emp["id"] and hist[0]["assignedBy"]["name"] == "Super Admin"

    bad = ASSET_HEADER + (
        "A,SN-1,Laptop,,,,,,2024-01-01,2027-01-01\n"                       # row 2 serial exists
        "B,SN-9,Laptop,,,,,,2024-01-01,2027-01-01\n"                       # row 3 ok
        "C,SN-9,Laptop,,,,,,2024-01-01,2027-01-01\n"                       # row 4 dup in file
        "D,SN-10,Laptop,,,assigned,,,2024-01-01,2027-01-01\n"              # row 5 assigned w/o assignee
        "E,SN-11,Laptop,,,retired,holder@x.io,,2024-01-01,2027-01-01\n"    # row 6 retired but assigned
        "F,SN-12,Laptop,,,,gone@x.io,,2024-01-01,2027-01-01\n"             # row 7 inactive employee
        "G,SN-13,Laptop,,,,nobody@x.io,,2024-01-01,2027-01-01\n"           # row 8 unknown employee
        "H,SN-14,Laptop,,,,,,nope,2027-01-01\n"                            # row 9 bad date
    )
    body = (await client.post("/assets/import", files=_upload(bad))).json()
    rows = {e["row"] for e in body["errors"]}
    assert rows == {2, 4, 5, 6, 7, 8, 9} and body["created"] == 0 and body["valid"] == 1
    assert (await client.get("/assets")).json()["meta"]["total"] == 3


async def test_import_skills_and_round_trip(client):
    text = "Name,Category,Description,Aliases,Status\nPython,Language,Snake,py; python3,\nGo,Language,,golang,inactive\n"
    r = await client.post("/skills/import", files=_upload(text))
    assert r.json()["created"] == 2
    py = (await client.get("/skills", params={"search": "python"})).json()["data"][0]
    assert py["aliases"] == ["py", "python3"] and py["status"] == "Active"

    dup = await client.post("/skills/import", files=_upload("Name\nPYTHON\nRust\nrust\n"))
    msgs = {e["row"]: e["message"] for e in dup.json()["errors"]}
    assert "already exists" in msgs[2] and "row 3" in msgs[4] and dup.json()["created"] == 0
    assert (await client.post("/skills/import", files=_upload("Name,Status\nX,sleepy\n"))).json()["errors"][0]["field"] == "Status"

    exported = (await client.get("/skills/export")).content.decode("utf-8-sig")
    for s in (await client.get("/skills")).json()["data"]:
        assert (await client.delete(f"/skills/{s['id']}")).status_code == 204
    assert (await client.post("/skills/import", files=_upload(exported))).json()["created"] == 2
    assert (await client.get("/skills")).json()["meta"]["total"] == 2


async def test_import_clients(client):
    text = "Name,Industry,Locations,Emails,Phone Numbers,Contact Person,Status\nAcme,Retail,Pune; Delhi,a@x.io; b@x.io,123,Jo,Inactive\n"
    assert (await client.post("/clients/import", files=_upload(text))).json()["created"] == 1
    c = (await client.get("/clients")).json()["data"][0]
    assert c["locations"] == ["Pune", "Delhi"] and c["emails"] == ["a@x.io", "b@x.io"] and c["status"] == "Inactive"
    again = (await client.post("/clients/import", files=_upload("Name\nacme\n"))).json()
    assert again["created"] == 0 and "already exists" in again["errors"][0]["message"]
