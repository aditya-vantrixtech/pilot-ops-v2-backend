from datetime import date

import pytest

PDF = ("id.pdf", b"%PDF-1.4 hello", "application/pdf")


def err(r):
    return r.json()["error"]


def upload(name="a.txt", content=b"hello"):
    return {"file": (name, content, "text/plain")}


async def set_salary(world, who, salary=123456):
    r = await world.admin.patch(f"/employees/{who.id}", json={"currentSalary": salary, "currency": "INR"})
    assert r.status_code == 200, r.text


# ---- foundation -----------------------------------------------------------------------
async def test_me_exposes_the_linked_employee_id(world):
    assert (await world.call(world.bob, "get", "/me")).json()["employeeId"] == world.bob.id
    assert (await world.admin.get("/me")).json()["employeeId"] is None  # superadmin: no employee


async def test_employee_role_is_seeded_and_protected(client):
    roles = (await client.get("/roles", params={"pageSize": 100})).json()["data"]
    role = next(r for r in roles if r["id"] == "role_employee")
    assert (role["name"], role["permissions"], role["isSystem"]) == ("Employee", [], True)
    assert (await client.delete("/roles/role_employee")).status_code == 409
    assert (await client.patch("/roles/role_employee", json={"name": "Staff"})).status_code == 409
    r = await client.patch("/roles/role_employee", json={"permissions": ["employees:view"]})
    assert r.status_code == 409


async def test_self_service_needs_a_linked_employee(world):
    for method, path in (("get", "/me/profile"), ("get", "/me/emergency-contacts"), ("get", "/me/documents"),
                         ("get", "/me/tickets"), ("get", "/me/summary")):
        r = await getattr(world.admin, method)(path)  # the superadmin has no employee record
        assert r.status_code == 403 and err(r)["code"] == "forbidden", path


# ---- profile --------------------------------------------------------------------------
async def test_profile_is_the_callers_own_and_never_has_salary(world):
    await set_salary(world, world.bob)
    r = await world.call(world.bob, "get", "/me/profile")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["id"] == world.bob.id and p["manager"]["id"] == world.alice.id
    assert set(p) == {
        "id", "createdAt", "updatedAt", "employeeCode", "name", "firstName", "lastName", "email", "phone",
        "birthday", "gender", "nationality", "maritalStatus", "bloodGroup", "address", "city", "state",
        "country", "postalCode", "title", "role", "department", "team", "manager", "status",
        "employmentType", "workMode", "joinDate", "workAnniversary", "location", "currentProject",
        "experience", "skills", "expertiseTags", "certifications", "emergencyContacts", "employmentHistory"}
    for secret in ("123456", "currentSalary", "currency", "noticePeriod", "probation", "permissions",
                   "onboardingTasks", "offboardingSteps", "exitDate", "managerId", "departmentId"):
        assert secret not in r.text, secret
    # a manager sees only their own record here, never a report's
    assert (await world.call(world.alice, "get", "/me/profile")).json()["id"] == world.alice.id


async def test_profile_edit_is_limited_to_contact_details(world):
    r = await world.call(world.bob, "patch", "/me/profile", json={
        "phone": "  +91 98765 43210 ", "address": " 12 MG Road ", "city": "Pune", "state": "MH",
        "country": "India", "postalCode": "411001", "maritalStatus": "Single", "bloodGroup": "O+"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert (p["phone"], p["address"], p["city"], p["postalCode"], p["bloodGroup"]) == (
        "+91 98765 43210", "12 MG Road", "Pune", "411001", "O+")
    # HR sees the change on the full record
    full = (await world.admin.get(f"/employees/{world.bob.id}")).json()
    assert full["phone"] == "+91 98765 43210" and full["city"] == "Pune"
    # blank clears an optional field; a partial patch leaves the rest
    r = await world.call(world.bob, "patch", "/me/profile", json={"address": "   "})
    assert r.json()["address"] is None and r.json()["city"] == "Pune"


@pytest.mark.parametrize("field,value", [
    ("currentSalary", 999999), ("salary", 1), ("firstName", "Eve"), ("email", "x@y.com"),
    ("managerId", "emp_x"), ("departmentId", "dep_x"), ("title", "CEO"), ("status", "inactive"),
    ("birthday", "1990-01-01"), ("employeeCode", "E-1"), ("joinDate", "2020-01-01"),
])
async def test_profile_rejects_fields_only_hr_may_change(world, field, value):
    r = await world.call(world.bob, "patch", "/me/profile", json={field: value})
    assert r.status_code == 422 and field in err(r)["fields"], r.text
    assert (await world.admin.get(f"/employees/{world.bob.id}")).json().get(field) != value


async def test_profile_validation(world):
    for body in ({"phone": None}, {"phone": "9" * 41}, {"city": "c" * 101}, {"bloodGroup": "O+ positive!"},
                 {"postalCode": "1" * 21}):
        r = await world.call(world.bob, "patch", "/me/profile", json=body)
        assert r.status_code == 422, body


# ---- emergency contacts ----------------------------------------------------------------
async def test_emergency_contact_crud_and_ownership(world):
    r = await world.call(world.bob, "post", "/me/emergency-contacts", json={
        "name": " Mira Rao ", "relationship": "Spouse", "phone": "999", "email": "mira@example.com"})
    assert r.status_code == 201, r.text
    c = r.json()
    assert (c["name"], c["employeeId"]) == ("Mira Rao", world.bob.id)
    assert (await world.call(world.bob, "get", "/me/emergency-contacts")).json() == [c]
    # it is the same record HR sees
    assert (await world.admin.get(f"/employees/{world.bob.id}/emergency-contacts")).json() == [c]

    r = await world.call(world.bob, "patch", f"/me/emergency-contacts/{c['id']}", json={"phone": "111", "email": None})
    assert r.status_code == 200 and (r.json()["phone"], r.json()["email"]) == ("111", None)
    # nobody else can touch it (404, as if it did not exist)
    for method, body in (("patch", {"phone": "1"}), ("delete", None)):
        kw = {"json": body} if body else {}
        r = await world.call(world.carol, method, f"/me/emergency-contacts/{c['id']}", **kw)
        assert r.status_code == 404, method
    assert (await world.call(world.carol, "get", "/me/emergency-contacts")).json() == []
    assert (await world.call(world.bob, "delete", f"/me/emergency-contacts/{c['id']}")).status_code == 204
    assert (await world.call(world.bob, "delete", f"/me/emergency-contacts/{c['id']}")).status_code == 404


async def test_emergency_contact_validation_and_limit(world):
    ok = {"name": "A", "relationship": "Friend", "phone": "1"}
    for bad, field in (({"name": " "}, "name"), ({"relationship": ""}, "relationship"),
                       ({"phone": "9" * 41}, "phone"), ({"email": "nope"}, "email")):
        r = await world.call(world.bob, "post", "/me/emergency-contacts", json={**ok, **bad})
        assert r.status_code == 422 and field in err(r)["fields"], bad
    for i in range(5):
        assert (await world.call(world.bob, "post", "/me/emergency-contacts", json={**ok, "name": f"C{i}"})).status_code == 201
    r = await world.call(world.bob, "post", "/me/emergency-contacts", json=ok)
    assert r.status_code == 422 and "_" in err(r)["fields"]
    assert (await world.call(world.carol, "post", "/me/emergency-contacts", json=ok)).status_code == 201  # per person


# ---- documents -------------------------------------------------------------------------
async def hr_upload(world, who, shared=False, type="Contract", name="contract.pdf"):
    r = await world.admin.post(
        f"/employees/{who.id}/documents", files={"file": (name, b"secret terms", "application/pdf")},
        data={"type": type, "sharedWithEmployee": "true" if shared else "false"})
    assert r.status_code == 201, r.text
    return r.json()


async def test_employee_sees_only_documents_hr_shares(world):
    hidden = await hr_upload(world, world.bob, shared=False, name="internal.pdf")
    shown = await hr_upload(world, world.bob, shared=True, name="offer.pdf", type="Offer Letter")
    assert hidden["sharedWithEmployee"] is False and shown["sharedWithEmployee"] is True

    docs = (await world.call(world.bob, "get", "/me/documents")).json()
    assert [d["id"] for d in docs] == [shown["id"]]
    d = docs[0]
    assert set(d) == {"id", "createdAt", "updatedAt", "name", "type", "sizeBytes", "url", "uploadedByMe"}
    assert d["uploadedByMe"] is False and d["url"].endswith(f"/api/v1/me/documents/{shown['id']}")
    # download works for the shared one, not for the unshared one or for someone else
    r = await world.call(world.bob, "get", f"/me/documents/{shown['id']}")
    assert r.status_code == 200 and r.content == b"secret terms"
    assert (await world.call(world.bob, "get", f"/me/documents/{hidden['id']}")).status_code == 404
    assert (await world.call(world.carol, "get", f"/me/documents/{shown['id']}")).status_code == 404
    assert (await world.call(world.carol, "get", "/me/documents")).json() == []

    # HR flips the switch
    r = await world.admin.patch(f"/employees/{world.bob.id}/documents/{hidden['id']}", json={"sharedWithEmployee": True})
    assert r.status_code == 200 and r.json()["sharedWithEmployee"] is True
    assert len((await world.call(world.bob, "get", "/me/documents")).json()) == 2
    await world.admin.patch(f"/employees/{world.bob.id}/documents/{shown['id']}", json={"sharedWithEmployee": False})
    assert [d["id"] for d in (await world.call(world.bob, "get", "/me/documents")).json()] == [hidden["id"]]


async def test_hr_document_endpoints_unchanged_and_still_permission_gated(world):
    doc = await hr_upload(world, world.bob, shared=True)
    assert doc["url"].endswith(f"/employees/{world.bob.id}/documents/{doc['id']}")
    # an ordinary employee cannot use the HR routes, not even for their own record
    for method, path in (("get", f"/employees/{world.bob.id}/documents"),
                         ("get", f"/employees/{world.bob.id}/documents/{doc['id']}"),
                         ("get", "/documents")):
        assert (await world.call(world.bob, method, path)).status_code == 403, path
    r = await world.admin.patch(f"/employees/{world.bob.id}/documents/{doc['id']}", json={"name": " "})
    assert r.status_code == 422
    r = await world.admin.patch(f"/employees/{world.bob.id}/documents/{doc['id']}", json={"name": "renamed.pdf", "type": "Contract"})
    assert r.status_code == 200 and r.json()["name"] == "renamed.pdf"
    assert (await world.admin.patch(f"/employees/{world.bob.id}/documents/doc_nope", json={"name": "x"})).status_code == 404
    assert (await world.admin.patch(f"/employees/{world.carol.id}/documents/{doc['id']}", json={"name": "x"})).status_code == 404


async def test_employee_uploads_and_deletes_their_own_documents(world):
    types = (await world.call(world.bob, "get", "/me/documents/types")).json()
    assert types == ["ID Proof", "Address Proof", "Certificate", "Other"]
    r = await world.call(world.bob, "post", "/me/documents", files={"file": PDF}, data={"type": "ID Proof"})
    assert r.status_code == 201, r.text
    mine = r.json()
    assert mine["uploadedByMe"] is True and mine["name"] == "id.pdf" and mine["sizeBytes"] == len(PDF[1])
    assert (await world.call(world.bob, "get", f"/me/documents/{mine['id']}")).content == PDF[1]
    # HR sees it on the employee's record, attributed to the employee's account
    hr_view = (await world.admin.get(f"/employees/{world.bob.id}/documents")).json()
    assert [d["id"] for d in hr_view] == [mine["id"]] and hr_view[0]["uploadedBy"]["name"] == "Bob"
    assert hr_view[0]["sharedWithEmployee"] is False  # visible to the owner as uploader, not "shared"
    # nobody else sees it
    assert (await world.call(world.carol, "get", f"/me/documents/{mine['id']}")).status_code == 404

    for bad_type in ("Contract", "Offer Letter", "nonsense"):
        r = await world.call(world.bob, "post", "/me/documents", files={"file": PDF}, data={"type": bad_type})
        assert r.status_code == 422 and "type" in err(r)["fields"], bad_type
    r = await world.call(world.bob, "post", "/me/documents", files={"file": PDF}, data={"type": "Other", "name": "x" * 256})
    assert r.status_code == 422

    shared = await hr_upload(world, world.bob, shared=True)
    r = await world.call(world.bob, "delete", f"/me/documents/{shared['id']}")
    assert r.status_code == 403 and err(r)["code"] == "forbidden"  # HR's documents stay
    assert (await world.call(world.carol, "delete", f"/me/documents/{mine['id']}")).status_code == 404
    assert (await world.call(world.bob, "delete", f"/me/documents/{mine['id']}")).status_code == 204
    assert (await world.call(world.bob, "get", f"/me/documents/{mine['id']}")).status_code == 404
    assert (await world.admin.get(f"/employees/{world.bob.id}/documents")).json()[0]["id"] == shared["id"]


async def test_files_route_still_needs_a_module_permission(world):
    doc = await hr_upload(world, world.bob, shared=True)
    stored = doc["url"].rsplit("/", 1)[-1]
    assert (await world.call(world.bob, "get", f"/files/{stored}")).status_code == 403


# ---- tickets ---------------------------------------------------------------------------
TICKET = {"subject": "VPN broken", "description": "Cannot connect", "type": "Access", "priority": "High"}


async def mk_ticket(world, who, **kw):
    r = await world.call(who, "post", "/me/tickets", json={**TICKET, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def test_employee_raises_a_ticket_as_themselves(world):
    r = await world.call(world.bob, "post", "/me/tickets", json={
        **TICKET, "subject": "  VPN broken  ",
        # none of these are accepted from the client
        "employeeId": world.carol.id, "assigneeId": world.alice.id, "status": "Closed", "departmentId": "dep_x"})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["id"].startswith("TKT-") and t["subject"] == "VPN broken" and t["status"] == "Open"
    assert t["employeeId"] == world.bob.id and t["requester"]["id"] == world.bob.id
    assert t["assignee"] is None and t["department"]["name"] == "Eng" and t["attachments"] == []
    # HR/IT sees it as an ordinary ticket from bob
    hr = (await world.admin.get(f"/tickets/{t['id']}")).json()
    assert hr["requester"]["id"] == world.bob.id and hr["status"] == "Open"


@pytest.mark.parametrize("bad,field", [
    ({"subject": "  "}, "subject"), ({"subject": "s" * 256}, "subject"), ({"type": "Plumbing"}, "type"),
    ({"priority": "Urgent"}, "priority"), ({"description": "d" * 5001}, "description"),
])
async def test_ticket_validation(world, bad, field):
    r = await world.call(world.bob, "post", "/me/tickets", json={**TICKET, **bad})
    assert r.status_code == 422 and field in err(r)["fields"], r.text


async def test_employees_only_see_their_own_tickets(world):
    mine = await mk_ticket(world, world.bob, subject="bob's printer")
    theirs = await mk_ticket(world, world.carol, subject="carol's laptop")
    r = await world.call(world.bob, "get", "/me/tickets")
    assert r.status_code == 200 and [t["id"] for t in r.json()["data"]] == [mine["id"]]
    assert r.json()["meta"]["total"] == 1
    assert (await world.call(world.bob, "get", f"/me/tickets/{mine['id']}")).status_code == 200
    for method, path, kw in (
        ("get", f"/me/tickets/{theirs['id']}", {}),
        ("post", f"/me/tickets/{theirs['id']}/comments", {"json": {"message": "hi"}}),
        ("post", f"/me/tickets/{theirs['id']}/attachments", {"files": upload()}),
        ("post", f"/me/tickets/{theirs['id']}/rating", {"json": {"satisfaction": 5}}),
    ):
        assert (await getattr(world.client, method)(path, headers=world.bob.h, **kw)).status_code == 404, path
    # filters
    await world.admin.patch(f"/tickets/{mine['id']}", json={"status": "In Progress"})
    q = await world.call(world.bob, "get", "/me/tickets", params={"status": "Open"})
    assert q.json()["meta"]["total"] == 0
    q = await world.call(world.bob, "get", "/me/tickets", params={"search": "PRINTER"})
    assert q.json()["meta"]["total"] == 1
    # the HR queue and summary stay closed to ordinary employees
    for path in ("/tickets", "/tickets/summary", f"/tickets/{mine['id']}"):
        assert (await world.call(world.bob, "get", path)).status_code == 403, path


async def test_comments_and_closed_tickets(world):
    t = await mk_ticket(world, world.bob)
    r = await world.call(world.bob, "post", f"/me/tickets/{t['id']}/comments", json={"message": "  any update? "})
    assert r.status_code == 201 and r.json()["message"] == "any update?" and r.json()["author"]["name"] == "Bob"
    await world.admin.post(f"/tickets/{t['id']}/comments", json={"message": "looking into it"})
    got = (await world.call(world.bob, "get", f"/me/tickets/{t['id']}")).json()
    assert [c["message"] for c in got["comments"]] == ["any update?", "looking into it"]
    for bad in ({"message": " "}, {"message": "m" * 5001}):
        assert (await world.call(world.bob, "post", f"/me/tickets/{t['id']}/comments", json=bad)).status_code == 422
    await world.admin.patch(f"/tickets/{t['id']}", json={"status": "Closed"})
    r = await world.call(world.bob, "post", f"/me/tickets/{t['id']}/comments", json={"message": "one more"})
    assert r.status_code == 409 and err(r)["code"] == "ticket_closed"
    r = await world.call(world.bob, "post", f"/me/tickets/{t['id']}/attachments", files=upload())
    assert r.status_code == 409 and err(r)["code"] == "ticket_closed"


async def test_ticket_attachments_use_the_self_service_download_route(world):
    t = await mk_ticket(world, world.bob)
    r = await world.call(world.bob, "post", f"/me/tickets/{t['id']}/attachments", files=upload("log.txt", b"stack trace"))
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["url"].endswith(f"/api/v1/me/tickets/{t['id']}/attachments/{a['id']}") and a["name"] == "log.txt"
    assert (await world.call(world.bob, "get", a["url"].split("/api/v1")[1])).content == b"stack trace"
    assert (await world.call(world.carol, "get", f"/me/tickets/{t['id']}/attachments/{a['id']}")).status_code == 404
    # an attachment IT added can be read but not removed by the employee
    r = await world.admin.post(f"/tickets/{t['id']}/attachments", files=upload("fix.txt", b"patch"))
    it_att = r.json()
    listed = (await world.call(world.bob, "get", f"/me/tickets/{t['id']}")).json()["attachments"]
    assert all("/me/tickets/" in x["url"] for x in listed) and len(listed) == 2
    assert (await world.call(world.bob, "get", f"/me/tickets/{t['id']}/attachments/{it_att['id']}")).content == b"patch"
    r = await world.call(world.bob, "delete", f"/me/tickets/{t['id']}/attachments/{it_att['id']}")
    assert r.status_code == 403
    assert (await world.call(world.bob, "delete", f"/me/tickets/{t['id']}/attachments/{a['id']}")).status_code == 204
    assert (await world.call(world.bob, "delete", f"/me/tickets/{t['id']}/attachments/{a['id']}")).status_code == 404
    # HR still sees the original (unrewritten) urls
    hr = (await world.admin.get(f"/tickets/{t['id']}")).json()["attachments"]
    assert all("/api/v1/files/" in x["url"] for x in hr)


async def test_rating_only_after_the_ticket_is_resolved(world):
    t = await mk_ticket(world, world.bob)
    url = f"/me/tickets/{t['id']}/rating"
    r = await world.call(world.bob, "post", url, json={"satisfaction": 5})
    assert r.status_code == 409 and err(r)["code"] == "ticket_not_resolved"
    await world.admin.patch(f"/tickets/{t['id']}", json={"status": "Resolved"})
    for bad in (0, 6, "x"):
        assert (await world.call(world.bob, "post", url, json={"satisfaction": bad})).status_code == 422
    r = await world.call(world.bob, "post", url, json={"satisfaction": 4})
    assert r.status_code == 200 and r.json()["satisfaction"] == 4
    assert (await world.call(world.bob, "post", url, json={"satisfaction": 5})).json()["satisfaction"] == 5
    await world.admin.patch(f"/tickets/{t['id']}", json={"status": "Closed"})
    assert (await world.call(world.bob, "post", url, json={"satisfaction": 3})).status_code == 200


# ---- home summary -----------------------------------------------------------------------
async def test_summary_counts_the_callers_own_work(world, monkeypatch):
    monkeypatch.setattr("app.api.v1.me.today", lambda: date(2026, 12, 20))
    empty = (await world.call(world.bob, "get", "/me/summary")).json()
    assert empty == {"employeeId": world.bob.id, "openTickets": 0,
                     "goals": {"active": 0, "proposed": 0, "awaitingMyApproval": 0},
                     "currentAppraisal": None, "appraisalsAwaitingMyReview": 0, "upcomingHolidays": []}

    t = await mk_ticket(world, world.bob)
    await mk_ticket(world, world.bob, subject="second")
    await mk_ticket(world, world.carol)  # someone else's
    await world.admin.patch(f"/tickets/{t['id']}", json={"status": "Resolved"})
    await world.goal(world.bob, title="proposed one")
    await world.goal(world.alice, world.bob, title="approved one")

    s = (await world.call(world.bob, "get", "/me/summary")).json()
    assert s["openTickets"] == 1 and s["goals"] == {"active": 1, "proposed": 1, "awaitingMyApproval": 0}
    a = (await world.call(world.alice, "get", "/me/summary")).json()
    assert a["goals"]["awaitingMyApproval"] == 1 and a["goals"]["proposed"] == 0  # bob's proposal waits for alice


async def test_summary_shows_current_appraisal_and_upcoming_holidays(world, monkeypatch):
    monkeypatch.setattr("app.api.v1.me.today", lambda: date(2026, 12, 20))
    cal = (await world.admin.post("/holiday-calendars", json={"financialYear": 2026, "floatingQuota": 2})).json()
    draft = (await world.admin.post("/holiday-calendars", json={"financialYear": 2025, "floatingQuota": 2})).json()
    days = ["2026-12-19", "2026-12-20", "2026-12-25", "2027-01-01", "2027-01-26", "2027-03-01", "2027-03-02"]
    for i, d in enumerate(days):
        await world.admin.post(f"/holiday-calendars/{cal['id']}/holidays",
                               json={"name": f"H{i}", "date": d, "type": "fixed" if i % 2 else "floating"})
    await world.admin.post(f"/holiday-calendars/{draft['id']}/holidays", json={"name": "Draft day", "date": "2025-12-25", "type": "fixed"})
    await world.admin.patch(f"/holiday-calendars/{cal['id']}", json={"status": "published"})

    s = (await world.call(world.bob, "get", "/me/summary")).json()
    assert [h["date"] for h in s["upcomingHolidays"]] == ["2026-12-20", "2026-12-25", "2027-01-01", "2027-01-26", "2027-03-01"]
    assert set(s["upcomingHolidays"][0]) == {"id", "name", "date", "type"}  # today counts, yesterday does not

    c = (await world.admin.post("/appraisal-cycles", json={
        "name": "H2 2026", "type": "half_yearly", "periodStart": "2026-07-01", "periodEnd": "2026-12-31",
        "selfDue": "2027-01-10", "managerDue": "2027-01-20"})).json()
    assert (await world.call(world.bob, "get", "/me/summary")).json()["currentAppraisal"] is None  # not launched
    await world.admin.post(f"/appraisal-cycles/{c['id']}/launch")
    s = (await world.call(world.bob, "get", "/me/summary")).json()
    cur = s["currentAppraisal"]
    assert cur["status"] == "pending_self" and cur["cycle"] == {"id": c["id"], "name": "H2 2026"}
    assert (cur["selfDue"], cur["managerDue"]) == ("2027-01-10", "2027-01-20")
    assert s["appraisalsAwaitingMyReview"] == 0
    # alice reviews bob: once bob submits, it shows up for her
    d = (await world.call(world.bob, "get", f"/appraisals/{cur['id']}")).json()
    items = [{"id": i["id"], "score": 4} for i in d["items"]]
    await world.call(world.bob, "put", f"/appraisals/{cur['id']}/self", json={"summary": "done", "items": items})
    await world.call(world.bob, "post", f"/appraisals/{cur['id']}/self/submit")
    assert (await world.call(world.alice, "get", "/me/summary")).json()["appraisalsAwaitingMyReview"] == 1
    assert (await world.call(world.bob, "get", "/me/summary")).json()["currentAppraisal"]["status"] == "self_submitted"
    await world.admin.post(f"/appraisal-cycles/{c['id']}/close")
    assert (await world.call(world.bob, "get", "/me/summary")).json()["currentAppraisal"] is None  # no longer open
