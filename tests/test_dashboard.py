from datetime import UTC, datetime, timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models import Ticket


async def test_empty_dashboards(client):
    s = (await client.get("/dashboard/summary")).json()
    assert all(v == 0 for v in s.values()) and len(s) == 10
    assert (await client.get("/dashboard/employee-distribution")).json() == []
    ts = (await client.get("/dashboard/ticket-status")).json()
    assert [t["status"] for t in ts] == ["Open", "In Progress", "Pending Approval", "Escalated", "Resolved", "Closed"]
    assert all(t["count"] == 0 for t in ts)
    rd = (await client.get("/recruitment/dashboard")).json()
    assert rd["stats"] == {"openJobs": 0, "totalCandidates": 0, "interviewsScheduled": 0, "offersReleased": 0, "joined": 0}
    assert len(rd["pipeline"]) == 8 and rd["sources"] == []


async def test_summary_and_distribution(client, make, engine):
    eng = await make.department("Engineering")
    ops = await make.department("Ops")
    await make.department("Empty")
    t_eng, t_ops = await make.team(eng["id"], "A"), await make.team(ops["id"], "B")
    for _ in range(2):
        await make.employee(eng, t_eng)
    await make.employee(eng, t_eng, status="onboarding")
    await make.employee(ops, t_ops, status="offboarding")
    gone = await make.employee(ops, t_ops)
    await client.delete(f"/employees/{gone['id']}")  # inactive: excluded everywhere

    asset = {"category": "Laptop", "purchaseDate": "2024-01-01", "warrantyExpiry": "2027-01-01"}
    emp = await make.employee(ops, t_ops)
    await client.post("/assets", json={"name": "a", "serialNumber": "1", **asset, "assignedToId": emp["id"]})
    await client.post("/assets", json={"name": "b", "serialNumber": "2", **asset})
    await client.post("/assets", json={"name": "c", "serialNumber": "3", **asset, "status": "Retired"})

    def tk(**kw):
        return {"subject": "s", "type": "Software", "priority": "Low", "employeeId": emp["id"], "departmentId": eng["id"], **kw}

    t1 = (await client.post("/tickets", json=tk())).json()
    t2 = (await client.post("/tickets", json=tk())).json()
    t3 = (await client.post("/tickets", json=tk())).json()
    await client.patch(f"/tickets/{t3['id']}", json={"status": "Resolved"})
    async with async_sessionmaker(engine)() as s:
        await s.execute(update(Ticket).where(Ticket.id == t1["id"]).values(due_at=datetime.now(UTC) - timedelta(hours=1)))
        await s.execute(update(Ticket).where(Ticket.id == t3["id"]).values(due_at=datetime.now(UTC) - timedelta(hours=1)))
        await s.commit()
    await client.patch(f"/tickets/{t2['id']}", json={"status": "In Progress"})

    s = (await client.get("/dashboard/summary")).json()
    assert s["employees"] == 5 and s["onboardingEmployees"] == 1 and s["offboardingEmployees"] == 1
    assert s["assets"] == 3 and s["assignedAssets"] == 1 and s["availableAssets"] == 1
    assert s["openTickets"] == 2 and s["breachedTickets"] == 1  # resolved-and-late is not "breached"

    dist = (await client.get("/dashboard/employee-distribution")).json()
    assert [(d["name"], d["count"]) for d in dist] == [("Engineering", 3), ("Ops", 2), ("Empty", 0)]
    assert set(dist[0]) == {"departmentId", "name", "count"}

    ts = {t["status"]: t["count"] for t in (await client.get("/dashboard/ticket-status")).json()}
    assert ts == {"Open": 1, "In Progress": 1, "Pending Approval": 0, "Escalated": 0, "Resolved": 1, "Closed": 0}


async def test_recruitment_dashboard(client, make):
    dep = await make.department("HR")
    rec = await make.employee(dep)
    acme = (await client.post("/clients", json={"name": "Acme"})).json()
    job = (await client.post("/jobs", json={"title": "J", "clientId": acme["id"], "departmentId": dep["id"]})).json()
    await client.post("/jobs", json={"title": "Closed one", "clientId": acme["id"], "departmentId": dep["id"], "status": "Closed"})

    async def cand(source, status="Applied"):
        c = (await client.post("/candidates", json={"firstName": "C", "email": "c@x.io", "jobId": job["id"], "recruiterId": rec["id"], "source": source, "status": status})).json()
        return c

    c1 = await cand("LinkedIn")
    await cand("LinkedIn", "Screening")
    await cand("Referral", "Joined")
    await cand("")
    await cand("  ")

    iv = {"candidateId": c1["id"], "jobId": job["id"], "round": "Screening", "interviewerId": rec["id"], "scheduledAt": "2030-01-01T10:00:00Z", "mode": "Phone"}
    i1 = (await client.post("/interviews", json=iv)).json()
    i2 = (await client.post("/interviews", json=iv)).json()
    i3 = (await client.post("/interviews", json=iv)).json()
    await client.patch(f"/interviews/{i2['id']}", json={"scheduledAt": "2030-01-02T10:00:00Z"})  # Rescheduled
    await client.patch(f"/interviews/{i3['id']}", json={"status": "Completed"})
    assert i1["status"] == "Scheduled"

    offer = {"candidateId": c1["id"], "jobId": job["id"], "approvedById": rec["id"], "offeredCTC": 10, "joiningDate": "2030-05-01", "offerDate": "2030-04-01", "expiryDate": "2030-04-10"}
    o1 = (await client.post("/offers", json=offer)).json()
    await client.post("/offers", json=offer)  # stays Draft
    await client.post(f"/offers/{o1['id']}/release")

    d = (await client.get("/recruitment/dashboard")).json()
    assert d["stats"] == {"openJobs": 1, "totalCandidates": 5, "interviewsScheduled": 2, "offersReleased": 1, "joined": 1}
    pipe = {p["status"]: p["count"] for p in d["pipeline"]}
    assert pipe["Applied"] == 3 and pipe["Screening"] == 1 and pipe["Joined"] == 1 and pipe["Rejected"] == 0
    assert d["sources"] == [
        {"source": "LinkedIn", "count": 2},
        {"source": "Unknown", "count": 2},
        {"source": "Referral", "count": 1},
    ]
