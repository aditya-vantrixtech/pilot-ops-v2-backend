import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import SlaPolicy, Ticket


@pytest.fixture
async def base(make):
    dep = await make.department("IT")
    team = await make.team(dep["id"])
    requester = await make.employee(dep, team, firstName="Rita")
    agent = await make.employee(dep, team, firstName="Alan")
    return {"dep": dep, "requester": requester, "agent": agent}


def _body(base, **kw):
    return {
        "subject": "Laptop won't boot",
        "description": "Black screen",
        "type": "Hardware",
        "priority": "High",
        "employeeId": base["requester"]["id"],
        "departmentId": base["dep"]["id"],
        **kw,
    }


async def _ticket(client, base, **kw):
    r = await client.post("/tickets", json=_body(base, **kw))
    assert r.status_code == 201, r.text
    return r.json()


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


async def test_create_sets_server_fields_and_refs(client, base):
    t = await _ticket(client, base, assigneeId=base["agent"]["id"])
    assert re.fullmatch(r"TKT-\d{4,}", t["id"])
    assert t["status"] == "Open" and t["slaStatus"] == "Within SLA" and t["satisfaction"] is None
    assert t["requester"]["id"] == base["requester"]["id"]
    assert t["assignee"]["id"] == base["agent"]["id"]
    assert t["department"] == {"id": base["dep"]["id"], "name": "IT"}
    assert t["comments"] == [] and t["attachments"] == []
    # High priority default SLA = 4h
    due, created = _parse(t["dueAt"]), _parse(t["createdAt"])
    assert timedelta(hours=3, minutes=59) < due - created < timedelta(hours=4, minutes=1)


async def test_ids_increment_and_sla_by_priority(client, base):
    a = await _ticket(client, base, priority="Low")
    b = await _ticket(client, base, priority="Medium")
    assert int(b["id"][4:]) == int(a["id"][4:]) + 1
    assert timedelta(hours=23, minutes=59) < _parse(a["dueAt"]) - _parse(a["createdAt"]) <= timedelta(hours=24, seconds=1)
    assert timedelta(hours=7, minutes=59) < _parse(b["dueAt"]) - _parse(b["createdAt"]) <= timedelta(hours=8, seconds=1)


async def test_sla_hours_come_from_policy_table(client, base, engine):
    async with async_sessionmaker(engine)() as s:
        s.add(SlaPolicy(priority="High", hours=1))
        await s.commit()
    t = await _ticket(client, base, priority="High")
    assert _parse(t["dueAt"]) - _parse(t["createdAt"]) <= timedelta(hours=1, seconds=1)


async def test_create_validation(client, base):
    r = await client.post("/tickets", json=_body(base, employeeId="emp_x", assigneeId="emp_y", departmentId="dep_z"))
    assert r.status_code == 422
    assert {"employeeId", "assigneeId", "departmentId"} <= set(r.json()["error"]["fields"])
    assert (await client.post("/tickets", json=_body(base, priority="Urgent"))).status_code == 422
    assert (await client.post("/tickets", json=_body(base, type="Other"))).status_code == 422
    assert (await client.post("/tickets", json=_body(base, subject=""))).status_code == 422


async def test_patch_status_reassign_priority(client, base):
    t = await _ticket(client, base, priority="High")
    url = f"/tickets/{t['id']}"
    r = await client.patch(url, json={"status": "In Progress", "assigneeId": base["agent"]["id"]})
    assert r.status_code == 200
    assert r.json()["status"] == "In Progress" and r.json()["assignee"]["name"].startswith("Alan")

    r = await client.patch(url, json={"priority": "Low"})  # recomputed from creation time
    assert _parse(r.json()["dueAt"]) - _parse(t["createdAt"]) == timedelta(hours=24)

    r = await client.patch(url, json={"assigneeId": None})
    assert r.json()["assignee"] is None
    assert (await client.patch(url, json={"status": "Nope"})).status_code == 422
    assert (await client.patch(url, json={"subject": "  "})).status_code == 422
    assert (await client.patch(url, json={"departmentId": "dep_x"})).status_code == 422
    assert (await client.patch("/tickets/TKT-0", json={"status": "Closed"})).status_code == 404


async def test_sla_status_breached_and_completed(client, base, engine):
    t = await _ticket(client, base)
    async with async_sessionmaker(engine)() as s:
        await s.execute(update(Ticket).where(Ticket.id == t["id"]).values(due_at=datetime.now(UTC) - timedelta(hours=1)))
        await s.commit()
    assert (await client.get(f"/tickets/{t['id']}")).json()["slaStatus"] == "Breached"
    r = await client.patch(f"/tickets/{t['id']}", json={"status": "Resolved"})
    assert r.json()["slaStatus"] == "Completed"
    r = await client.patch(f"/tickets/{t['id']}", json={"status": "Escalated"})
    assert r.json()["slaStatus"] == "Breached"


async def test_list_filters_search_and_sla_filter(client, base, engine):
    a = await _ticket(client, base, subject="VPN down", type="Access", priority="High")
    b = await _ticket(client, base, subject="Printer jam", type="Hardware", priority="Low", assigneeId=base["agent"]["id"])
    other = await client.post("/tickets", json=_body(base, subject="Excel crash", type="Software", employeeId=base["agent"]["id"]))
    c = other.json()
    await client.patch(f"/tickets/{c['id']}", json={"status": "Closed"})
    async with async_sessionmaker(engine)() as s:
        await s.execute(update(Ticket).where(Ticket.id == a["id"]).values(due_at=datetime.now(UTC) - timedelta(minutes=5)))
        await s.commit()

    def ids(r):
        return {x["id"] for x in r.json()["data"]}

    assert ids(await client.get("/tickets", params={"type": "Hardware"})) == {b["id"]}
    assert ids(await client.get("/tickets", params={"priority": "High"})) == {a["id"], c["id"]}
    assert ids(await client.get("/tickets", params={"status": "Closed"})) == {c["id"]}
    assert ids(await client.get("/tickets", params={"assigneeId": base["agent"]["id"]})) == {b["id"]}
    assert ids(await client.get("/tickets", params={"employeeId": base["agent"]["id"]})) == {c["id"]}
    assert ids(await client.get("/tickets", params={"slaStatus": "Breached"})) == {a["id"]}
    assert ids(await client.get("/tickets", params={"slaStatus": "Completed"})) == {c["id"]}
    assert ids(await client.get("/tickets", params={"slaStatus": "Within SLA"})) == {b["id"]}
    assert ids(await client.get("/tickets", params={"search": "vpn"})) == {a["id"]}
    assert ids(await client.get("/tickets", params={"search": b["id"]})) == {b["id"]}
    assert (await client.get("/tickets", params={"slaStatus": "Late"})).status_code == 422

    r = await client.get("/tickets", params={"sort": "subject", "pageSize": 2})
    assert [x["subject"] for x in r.json()["data"]] == ["Excel crash", "Printer jam"]
    assert r.json()["meta"] == {"page": 1, "pageSize": 2, "total": 3}


async def test_comments(client, base):
    t = await _ticket(client, base)
    r = await client.post(f"/tickets/{t['id']}/comments", json={"message": "Looking into it"})
    assert r.status_code == 201
    c = r.json()
    assert c["author"] == {"id": "usr_superadmin", "name": "Super Admin"} and c["ticketId"] == t["id"]
    assert c["createdAt"]
    r = await client.post(f"/tickets/{t['id']}/comments", json={"message": "Fixed"})
    got = (await client.get(f"/tickets/{t['id']}")).json()
    assert [x["message"] for x in got["comments"]] == ["Looking into it", "Fixed"]
    assert got["updatedAt"] >= t["updatedAt"]
    assert (await client.post(f"/tickets/{t['id']}/comments", json={"message": ""})).status_code == 422
    assert (await client.post("/tickets/TKT-0/comments", json={"message": "x"})).status_code == 404


async def test_comment_author_resolves_employee_name(client, base, engine):
    from app.models import TicketComment

    t = await _ticket(client, base)
    async with async_sessionmaker(engine)() as s:
        s.add(TicketComment(ticket_id=t["id"], author_id=base["agent"]["id"], message="hi"))
        await s.commit()
    got = (await client.get(f"/tickets/{t['id']}")).json()
    assert got["comments"][0]["author"]["id"] == base["agent"]["id"]
    assert got["comments"][0]["author"]["name"].startswith("Alan")


async def test_attachments(client, base):
    t = await _ticket(client, base)
    url = f"/tickets/{t['id']}/attachments"
    r = await client.post(url, files={"file": ("shot.png", b"\x89PNG....", "image/png")})
    assert r.status_code == 201, r.text
    a = r.json()
    assert a["name"] == "shot.png" and a["sizeBytes"] == 8 and a["uploadedById"] == "usr_superadmin"
    assert a["ticketId"] == t["id"]

    dl = await client.get(a["url"].split("/api/v1", 1)[1])
    assert dl.status_code == 200 and dl.content == b"\x89PNG...."

    assert len((await client.get(f"/tickets/{t['id']}")).json()["attachments"]) == 1
    assert (await client.delete(f"{url}/att_missing")).status_code == 404
    assert (await client.delete(f"{url}/{a['id']}")).status_code == 204
    assert (await client.get(f"/tickets/{t['id']}")).json()["attachments"] == []
    assert (await client.get(a["url"].split("/api/v1", 1)[1])).status_code == 404  # file removed from disk
    assert (await client.post("/tickets/TKT-0/attachments", files={"file": ("a.txt", b"x")})).status_code == 404


async def test_rating(client, base):
    t = await _ticket(client, base)
    r = await client.post(f"/tickets/{t['id']}/rating", json={"satisfaction": 4})
    assert r.status_code == 200 and r.json()["satisfaction"] == 4
    assert (await client.post(f"/tickets/{t['id']}/rating", json={"satisfaction": 0})).status_code == 422
    assert (await client.post(f"/tickets/{t['id']}/rating", json={"satisfaction": 6})).status_code == 422
    assert (await client.post("/tickets/TKT-0/rating", json={"satisfaction": 3})).status_code == 404


async def test_summary(client, base, engine):
    empty = (await client.get("/tickets/summary")).json()
    assert empty["total"] == 0 and empty["averageCsat"] is None
    assert [x["status"] for x in empty["byStatus"]] == ["Open", "In Progress", "Pending Approval", "Escalated", "Resolved", "Closed"]

    a = await _ticket(client, base, priority="High")
    b = await _ticket(client, base, priority="Low")
    c = await _ticket(client, base, priority="Low")
    await client.patch(f"/tickets/{b['id']}", json={"status": "Resolved"})
    await client.post(f"/tickets/{b['id']}/rating", json={"satisfaction": 5})
    await client.post(f"/tickets/{c['id']}/rating", json={"satisfaction": 4})
    async with async_sessionmaker(engine)() as s:
        await s.execute(update(Ticket).where(Ticket.id == a["id"]).values(due_at=datetime.now(UTC) - timedelta(hours=1)))
        await s.commit()

    s = (await client.get("/tickets/summary")).json()
    assert s["total"] == 3
    st = {x["status"]: x["count"] for x in s["byStatus"]}
    assert st["Open"] == 2 and st["Resolved"] == 1 and st["Closed"] == 0
    pr = {x["priority"]: x["count"] for x in s["byPriority"]}
    assert pr == {"High": 1, "Medium": 0, "Low": 2}
    sla = {x["slaStatus"]: x["count"] for x in s["bySla"]}
    assert sla == {"Within SLA": 1, "Breached": 1, "Completed": 1}
    assert s["averageCsat"] == 4.5
