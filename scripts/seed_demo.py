"""Load a coherent demo dataset (org, employees, users & access, assets, helpdesk, recruitment).

Run from the repo root, after `alembic upgrade head`:   python scripts/seed_demo.py

Development only: refuses unless ENV=development. Idempotent: exits without changes if the demo
data is already there. Never deletes anything. Everything goes through the real API in-process, so
validation, SLA due dates, assignment history etc. behave exactly as in production.

Also loads (each part skipped when already present, so it works on an existing demo database too):
holiday calendars, appraisal cycles with goals, and the employee self-service data (including the
employee Aditya H, login aditya.h@candentech.com, plus logins for every other employee).

Demo logins (all with password Demo@1234): hr.manager, recruiter, it.support, engineer, viewer, aditya.h.
"""

import asyncio
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from app.api.deps import get_current_user  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.permissions import ALL_PERMISSIONS  # noqa: E402
from app.main import app  # noqa: E402
from app.schemas.common import CurrentUser  # noqa: E402

DEMO_PASSWORD = "Demo@1234"
TODAY = date.today()
NOW = datetime.now(UTC)


def d(days: int) -> str:
    """ISO date `days` from today (negative = past)."""
    return (TODAY + timedelta(days=days)).isoformat()


def at(days: int, hour: int = 11) -> str:
    return (NOW + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0).isoformat()


class Api:
    def __init__(self, client: httpx.AsyncClient):
        self.c = client

    async def call(self, method: str, path: str, json=None, ok=(200, 201, 204)):
        r = await self.c.request(method, path, json=json)
        if r.status_code not in ok:
            raise SystemExit(f"{method} {path} -> {r.status_code}: {r.text}\nbody: {json}")
        return r.json() if r.content else None

    def post(self, path, json=None):
        return self.call("POST", path, json)

    def patch(self, path, json):
        return self.call("PATCH", path, json)

    def put(self, path, json):
        return self.call("PUT", path, json)


async def seed(api: Api) -> dict[str, int]:
    n: dict[str, int] = {}

    # ---- organisation -------------------------------------------------------------------
    dept = {}
    for name in ("Engineering", "Human Resources", "IT Support"):
        dept[name] = (await api.post("/departments", {"name": name}))["id"]
    team = {}
    for name, dep in (("Platform", "Engineering"), ("Product", "Engineering"),
                      ("Talent", "Human Resources"), ("Helpdesk", "IT Support")):
        team[name] = (await api.post("/teams", {"name": name, "departmentId": dept[dep]}))["id"]
    n["departments"], n["teams"] = len(dept), len(team)

    # ---- skills -------------------------------------------------------------------------
    skill_defs = [
        ("Python", "Backend"), ("FastAPI", "Backend"), ("PostgreSQL", "Data"), ("React", "Frontend"),
        ("TypeScript", "Frontend"), ("AWS", "Cloud"), ("Docker", "Cloud"), ("Cybersecurity", "Security"),
        ("Recruiting", "HR"), ("Figma", "Design"),
    ]
    skill = {}
    for name, cat in skill_defs:
        skill[name] = (await api.post("/skills", {"name": name, "category": cat})).get("id")
    n["skills"] = len(skill)

    # ---- employees ----------------------------------------------------------------------
    async def emp(code, first, last, title, role, dep, tm, manager=None, **kw):
        body = {
            "employeeCode": code, "firstName": first, "lastName": last,
            "email": f"{first}.{last}@example.com".lower(), "phone": f"+91 98{code[-4:]}0{code[-3:]}",
            "title": title, "role": role, "departmentId": dept[dep], "teamId": team[tm],
            "managerId": manager, "location": "Pune", "currency": "INR", **kw,
        }
        return (await api.post("/employees", body))["id"]

    e = {}
    e["priya"] = await emp("E-1001", "Priya", "Sharma", "HR Manager", "Manager", "Human Resources", "Talent",
                           joinDate=d(-1500), birthday=d(10 - 365 * 34), workMode="office",
                           experience=11, currentSalary=2400000, skillIds=[skill["Recruiting"]],
                           gender="Female", nationality="Indian")
    e["rahul"] = await emp("E-1002", "Rahul", "Mehta", "Engineering Manager", "Manager", "Engineering",
                           "Platform", joinDate=d(-1800), birthday=d(25 - 365 * 38), workMode="hybrid",
                           experience=14, currentSalary=3600000,
                           skillIds=[skill["Python"], skill["AWS"], skill["PostgreSQL"]])
    e["ananya"] = await emp("E-1003", "Ananya", "Iyer", "Senior Backend Engineer", "Developer",
                            "Engineering", "Platform", e["rahul"], joinDate=d(-900),
                            birthday=d(3 - 365 * 30), workMode="hybrid", experience=8, currentSalary=2200000,
                            skillIds=[skill["Python"], skill["FastAPI"], skill["PostgreSQL"], skill["Docker"]],
                            currentProject="Billing platform", expertiseTags=["APIs", "Performance"],
                            certifications=["AWS Solutions Architect"])
    e["karan"] = await emp("E-1004", "Karan", "Patel", "Frontend Engineer", "Developer", "Engineering",
                           "Product", e["rahul"], status="probation", joinDate=d(-60),
                           birthday=d(40 - 365 * 26), workMode="remote", experience=3,
                           currentSalary=1200000, skillIds=[skill["React"], skill["TypeScript"]],
                           currentProject="Customer portal")
    e["sneha"] = await emp("E-1005", "Sneha", "Kulkarni", "Technical Recruiter", "Recruiter",
                           "Human Resources", "Talent", e["priya"], joinDate=d(-700),
                           birthday=d(70 - 365 * 29), workMode="office", experience=5,
                           currentSalary=1100000, skillIds=[skill["Recruiting"]])
    e["vikram"] = await emp("E-1006", "Vikram", "Singh", "IT Support Lead", "Lead", "IT Support",
                            "Helpdesk", joinDate=d(-1200), birthday=d(15 - 365 * 36), workMode="office",
                            experience=12, currentSalary=1800000,
                            skillIds=[skill["Cybersecurity"], skill["AWS"]])
    e["meera"] = await emp("E-1007", "Meera", "Nair", "IT Support Engineer", "Support", "IT Support",
                           "Helpdesk", e["vikram"], joinDate=d(-400), birthday=d(100 - 365 * 27),
                           workMode="office", experience=4, currentSalary=900000,
                           skillIds=[skill["Cybersecurity"]])
    e["arjun"] = await emp("E-1008", "Arjun", "Rao", "Product Designer", "Designer", "Engineering",
                           "Product", e["rahul"], status="onboarding", joinDate=d(5),
                           birthday=d(200 - 365 * 28), workMode="hybrid", experience=5,
                           currentSalary=1500000, skillIds=[skill["Figma"], skill["React"]])
    n["employees"] = len(e)

    for dep, head in (("Engineering", "rahul"), ("Human Resources", "priya"), ("IT Support", "vikram")):
        await api.patch(f"/departments/{dept[dep]}", {"headId": e[head]})
    for tm, lead in (("Platform", "rahul"), ("Product", "rahul"), ("Talent", "sneha"), ("Helpdesk", "vikram")):
        await api.patch(f"/teams/{team[tm]}", {"leadId": e[lead]})

    # employee extras
    await api.post(f"/employees/{e['ananya']}/emergency-contacts",
                   {"name": "Suresh Iyer", "relationship": "Father", "phone": "+91 99000 11111"})
    await api.post(f"/employees/{e['karan']}/emergency-contacts",
                   {"name": "Nisha Patel", "relationship": "Spouse", "phone": "+91 99000 22222",
                    "email": "nisha.patel@example.com"})
    await api.post(f"/employees/{e['ananya']}/employment-history",
                   {"title": "Backend Engineer", "departmentId": dept["Engineering"],
                    "startDate": d(-900), "endDate": d(-300), "type": "Promotion"})
    await api.post(f"/employees/{e['ananya']}/employment-history",
                   {"title": "Senior Backend Engineer", "departmentId": dept["Engineering"],
                    "startDate": d(-300), "type": "Current"})
    for i, (title, cat) in enumerate((("Sign employment contract", "HR"), ("Set up laptop and accounts", "IT"),
                                      ("Meet the team", "Culture"), ("Security awareness training", "Compliance"))):
        await api.post(f"/employees/{e['arjun']}/onboarding-tasks",
                       {"title": title, "category": cat, "completed": i == 0, "dueDate": d(3 + i),
                        "assigneeId": e["priya"] if cat == "HR" else e["vikram"]})
    await api.put(f"/employees/{e['karan']}/probation",
                  {"isOnProbation": True, "startDate": d(-60), "endDate": d(120), "reviewDate": d(90),
                   "status": "ongoing"})
    await api.put(f"/employees/{e['ananya']}/permissions",
                  [{"name": "VPN", "granted": True}, {"name": "Production access", "granted": True}])

    # ---- users & access -----------------------------------------------------------------
    def role(name, desc, perms):
        return api.post("/roles", {"name": name, "description": desc, "permissions": perms})

    def mod(m, *acts):
        return [f"{m}:{a}" for a in acts]

    view_all = [f"{m}:view" for m in ("employees", "assets", "documents", "recruitment", "helpdesk",
                                      "organization", "analytics")]
    roles = {
        "HR Manager": await role(
            "HR Manager", "People operations and recruitment oversight",
            mod("employees", "view", "create", "edit", "delete", "export") + mod("documents", "view", "create", "edit", "delete")
            + mod("organization", "view", "create", "edit", "delete") + mod("recruitment", "view", "create", "edit", "delete", "export")
            + mod("analytics", "view") + mod("users", "view") + mod("assets", "view") + mod("helpdesk", "view", "create")
            + mod("holidays", "create", "update", "delete") + mod("appraisals", "view", "create", "edit", "delete")),
        "Recruiter": await role(
            "Recruiter", "Manages jobs, candidates, interviews and offers",
            mod("recruitment", "view", "create", "edit", "export") + mod("employees", "view") + mod("organization", "view")
            + mod("analytics", "view")),
        "IT Support": await role(
            "IT Support", "Helpdesk and asset management",
            mod("helpdesk", "view", "create", "edit", "delete") + mod("assets", "view", "create", "edit", "delete", "export")
            + mod("employees", "view") + mod("analytics", "view")),
        "Viewer": await role("Viewer", "Read-only access across modules", view_all),
    }
    role_id = {k: v["id"] for k, v in roles.items()}
    role_id["Employee"] = "role_employee"  # seeded system role (self-service only)
    for username, name, rl, emp_key in (
        ("hr.manager", "Priya Sharma", "HR Manager", "priya"),
        ("recruiter", "Sneha Kulkarni", "Recruiter", "sneha"),
        ("it.support", "Vikram Singh", "IT Support", "vikram"),
        ("engineer", "Ananya Iyer", "Employee", "ananya"),
        ("viewer", "Arjun Rao", "Viewer", "arjun"),
    ):
        await api.post("/users", {
            "username": username, "name": name, "email": f"{username.replace('.', '')}@example.com",
            "roleId": role_id[rl], "password": DEMO_PASSWORD, "employeeId": e[emp_key],
            "mustChangePassword": False,
        })
    n["roles"], n["users"] = len(roles), 5

    # ---- assets -------------------------------------------------------------------------
    asset_defs = [
        ("MacBook Pro 14", "MBP-24-0001", "Laptop", "Apple", "M3 Pro", "Pune HQ", -300, 800, "ananya"),
        ("Dell Latitude 7440", "DL-24-0002", "Laptop", "Dell", "Latitude 7440", "Pune HQ", -200, 900, "karan"),
        ("ThinkPad T14", "TP-23-0003", "Laptop", "Lenovo", "T14 Gen 3", "Pune HQ", -500, 600, "sneha"),
        ("Dell UltraSharp 27", "DU-23-0004", "Monitor", "Dell", "U2723QE", "Pune HQ", -450, 20, "rahul"),
        ("iPhone 14", "IP-23-0005", "Phone", "Apple", "iPhone 14", "Pune HQ", -600, 150, "vikram"),
        ("HP EliteBook 840", "HP-22-0006", "Laptop", "HP", "EliteBook 840 G9", "Store room", -700, 400, None),
        ("Logitech MX Keys", "LG-24-0007", "Accessory", "Logitech", "MX Keys", "Store room", -100, 600, None),
        ("Dell Latitude 5420", "DL-20-0008", "Laptop", "Dell", "Latitude 5420", "Store room", -1500, -100, None),
    ]
    assets = []
    for name, serial, cat, brand, model, loc, p, w, who in asset_defs:
        body = {"name": name, "serialNumber": serial, "category": cat, "brand": brand, "model": model,
                "location": loc, "purchaseDate": d(p), "warrantyExpiry": d(w)}
        if who:
            body["assignedToId"] = e[who]
        assets.append(await api.post("/assets", body))
    await api.patch(f"/assets/{assets[5]['id']}", {"status": "In Repair"})  # HP EliteBook
    await api.patch(f"/assets/{assets[7]['id']}", {"status": "Retired"})  # old Dell
    await api.post(f"/assets/{assets[2]['id']}/assign", {"employeeId": e["meera"]})  # re-assign ThinkPad
    n["assets"] = len(assets)

    # ---- helpdesk -----------------------------------------------------------------------
    def t(subject, desc, typ, prio, who, assignee, dep="IT Support"):
        return api.post("/tickets", {"subject": subject, "description": desc, "type": typ, "priority": prio,
                                     "employeeId": e[who], "assigneeId": e[assignee] if assignee else None,
                                     "departmentId": dept[dep]})

    tickets = [
        await t("VPN keeps disconnecting", "VPN drops every ~10 minutes when working from home.", "Software", "High", "ananya", "meera"),
        await t("Laptop battery drains quickly", "Battery lasts under 2 hours after the latest update.", "Hardware", "Medium", "karan", "meera"),
        await t("Request access to staging database", "Need read-only access for the billing migration.", "Access", "Medium", "ananya", "vikram"),
        await t("New monitor for onboarding", "Arjun joins next week and needs a monitor and keyboard.", "Asset", "Low", "arjun", "vikram"),
        await t("Cannot print from Talent floor", "Printer on level 2 shows offline for the whole team.", "Hardware", "Low", "sneha", "meera"),
        await t("Install Figma enterprise licence", "Licence required for design handover.", "Software", "Medium", "arjun", None),
    ]
    await api.patch(f"/tickets/{tickets[0]['id']}", {"status": "In Progress"})
    await api.patch(f"/tickets/{tickets[2]['id']}", {"status": "Pending Approval"})
    await api.patch(f"/tickets/{tickets[4]['id']}", {"status": "Resolved"})
    await api.post(f"/tickets/{tickets[4]['id']}/rating", {"satisfaction": 5})
    await api.patch(f"/tickets/{tickets[1]['id']}", {"status": "Escalated"})
    await api.post(f"/tickets/{tickets[0]['id']}/comments", {"message": "Reproduced on the home network, checking the gateway config."})
    await api.post(f"/tickets/{tickets[0]['id']}/comments", {"message": "Rolled out a new VPN profile; please confirm after a day."})
    await api.post(f"/tickets/{tickets[2]['id']}/comments", {"message": "Waiting for manager approval from Rahul."})
    await api.post(f"/tickets/{tickets[4]['id']}/comments", {"message": "Print server restarted, printer is back online."})
    n["tickets"] = len(tickets)

    # ---- recruitment --------------------------------------------------------------------
    c_int = await api.post("/clients", {
        "name": "VantrixTech (Internal)", "industry": "Technology", "website": "https://example.com",
        "description": "Internal hiring for VantrixTech teams", "locations": ["Pune"],
        "emails": ["talent@example.com"], "contactPerson": "Priya Sharma"})
    c_ext = await api.post("/clients", {
        "name": "Northwind Retail", "industry": "Retail", "website": "https://northwind.example.com",
        "description": "Retail chain building a new e-commerce platform", "locations": ["Mumbai", "Remote"],
        "emails": ["hiring@northwind.example.com"], "phoneNumbers": ["+91 22 5550 0000"],
        "contactPerson": "Dev Malhotra"})

    def job(title, client, dep, exp, loc, mode, vac, status, skills, desc, closing):
        return api.post("/jobs", {
            "title": title, "description": desc, "clientId": client["id"], "departmentId": dept[dep],
            "employmentType": "Full-time", "experience": exp, "location": loc, "workMode": mode,
            "vacancies": vac, "status": status, "skillIds": [skill[s] for s in skills],
            "responsibilities": ["Own features end to end", "Collaborate with product and design", "Review code and mentor peers"],
            "requirements": [f"{exp} of relevant experience", "Strong communication", "Hands-on with " + ", ".join(skills[:2])],
            "benefits": ["Health insurance", "Flexible hours", "Learning budget"],
            "postedDate": d(-20), "closingDate": d(closing)})

    jobs = {
        "backend": await job("Senior Backend Engineer", c_int, "Engineering", "5+ years", "Pune", "Hybrid", 2, "Open",
                             ["Python", "FastAPI", "PostgreSQL"], "Build and scale our core APIs.", 30),
        "frontend": await job("Frontend Engineer (React)", c_ext, "Engineering", "3+ years", "Mumbai", "Remote", 1, "Open",
                              ["React", "TypeScript"], "Build the Northwind storefront UI.", 25),
        "devops": await job("DevOps Engineer", c_int, "IT Support", "4+ years", "Pune", "Office", 1, "Open",
                            ["AWS", "Docker", "Cybersecurity"], "Own CI/CD and cloud security posture.", 40),
        "designer": await job("Product Designer", c_ext, "Engineering", "4+ years", "Remote", "Remote", 1, "On Hold",
                              ["Figma"], "Design the checkout experience.", 60),
    }

    def cand(first, last, company, desig, exp, notice, cur, exp_ctc, loc, jobkey, skills, status, source, recruiter, ref=None):
        return api.post("/candidates", {
            "firstName": first, "lastName": last, "email": f"{first}.{last}@example.com".lower(),
            "phone": "+91 90000 " + str(10000 + len(first) * 1111 + len(last) * 77), "currentCompany": company,
            "designation": desig, "experience": exp, "noticePeriod": notice, "currentCTC": cur,
            "expectedCTC": exp_ctc, "location": loc, "jobId": jobs[jobkey]["id"],
            "skillIds": [skill[s] for s in skills], "status": status, "source": source,
            "recruiterId": e[recruiter], "referenceId": ref})

    cands = {
        "rohan": await cand("Rohan", "Desai", "Infosys", "Software Engineer", 6, 60, 2000000, 2800000, "Pune",
                            "backend", ["Python", "FastAPI", "PostgreSQL"], "Manager Round", "LinkedIn", "sneha"),
        "isha": await cand("Isha", "Kapoor", "Flipkart", "Frontend Developer", 4, 30, 1600000, 2200000, "Bengaluru",
                           "frontend", ["React", "TypeScript"], "Technical Round", "Referral", "sneha", e["karan"]),
        "aditya": await cand("Aditya", "Verma", "TCS", "Cloud Engineer", 5, 90, 1500000, 2000000, "Pune",
                             "devops", ["AWS", "Docker"], "Applied", "Naukri", "sneha"),
        "neha": await cand("Neha", "Joshi", "Wipro", "Backend Developer", 7, 45, 2400000, 3000000, "Mumbai",
                           "backend", ["Python", "PostgreSQL"], "Offer Released", "Careers page", "sneha"),
        "sameer": await cand("Sameer", "Khan", "Zoho", "UI Developer", 3, 30, 1100000, 1500000, "Remote",
                             "frontend", ["React"], "Rejected", "Job board", "sneha"),
    }
    cid = {k: v["id"] for k, v in cands.items()}
    await api.post(f"/candidates/{cid['rohan']}/notes", {"message": "Strong system design; good culture fit."})
    await api.post(f"/candidates/{cid['isha']}/notes", {"message": "Referred by Karan. Portfolio is impressive."})
    await api.post(f"/candidates/{cid['neha']}/notes", {"message": "Negotiated CTC; offer approved by HR."})
    await api.post(f"/candidates/{cid['sameer']}/notes", {"message": "Not enough TypeScript depth for this role."})

    def interview(key, job_key, rnd, who, days, mode, link=None):
        return api.post("/interviews", {
            "candidateId": cid[key], "jobId": jobs[job_key]["id"], "round": rnd, "interviewerId": e[who],
            "scheduledAt": at(days), "duration": 60, "mode": mode, "meetingLink": link})

    iv_done = await interview("rohan", "backend", "Technical Round", "ananya", -6, "Online", "https://meet.example.com/rohan-tech")
    await api.patch(f"/interviews/{iv_done['id']}", {
        "status": "Completed", "rating": 4, "recommendation": "Proceed",
        "feedback": "Solid Python and API design, minor gaps in query tuning."})
    iv_done2 = await interview("neha", "backend", "HR Round", "priya", -10, "Office")
    await api.patch(f"/interviews/{iv_done2['id']}", {
        "status": "Completed", "rating": 5, "recommendation": "Hire", "feedback": "Excellent fit and expectations aligned."})
    await interview("rohan", "backend", "Manager Round", "rahul", 2, "Online", "https://meet.example.com/rohan-mgr")
    await interview("isha", "frontend", "Technical Round", "karan", 1, "Online", "https://meet.example.com/isha-tech")

    offer_rel = await api.post("/offers", {
        "candidateId": cid["neha"], "jobId": jobs["backend"]["id"], "approvedById": e["priya"],
        "offeredCTC": 3000000, "currency": "INR", "joiningDate": d(45), "offerDate": d(-2),
        "expiryDate": d(8), "remarks": "Includes joining bonus."})
    await api.post(f"/offers/{offer_rel['id']}/release")
    n.update(clients=2, jobs=len(jobs), candidates=len(cands), interviews=4, offers=1)
    return n


# ---- holidays, appraisals and employee self-service ----------------------------------------
PORTAL_EMPLOYEE_CODE = "E-1009"
PORTAL_EMAIL = "aditya.h@candentech.com"
PORTAL_USERNAME = "aditya.h"


def years_back(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 Feb
        return day.replace(year=day.year - years, day=28)


def financial_year(day: date) -> int:
    return day.year if day.month >= 4 else day.year - 1


class Acting:
    """Who the in-process API calls run as. Default: superadmin. `as_user` switches to a real
    user (their own role and linked employee), so self-service endpoints behave as for that person."""

    def __init__(self, admin: CurrentUser):
        self.admin = admin
        self.user_id: str | None = None

    async def __call__(self) -> CurrentUser:
        if self.user_id is None:
            return self.admin
        from sqlalchemy import select

        from app.api.deps import _principal
        from app.core.db import SessionLocal
        from app.models.user import User

        async with SessionLocal() as db:
            user = (await db.execute(select(User).where(User.id == self.user_id))).unique().scalar_one()
            return _principal(user)

    async def user_of_employee(self, employee_id: str | None) -> str | None:
        if employee_id is None:
            return None
        from sqlalchemy import select

        from app.core.db import SessionLocal
        from app.models.user import User

        async with SessionLocal() as db:
            return (await db.execute(select(User.id).where(User.employee_id == employee_id))).scalar()

    def as_employee(self, user_id: str | None):
        """`with acting.as_employee(uid):` runs the calls inside as that user (None = superadmin)."""
        from contextlib import contextmanager

        @contextmanager
        def ctx():
            before, self.user_id = self.user_id, user_id
            try:
                yield
            finally:
                self.user_id = before

        return ctx()


async def listing(api: Api, path: str, **params) -> list[dict]:
    r = await api.c.get(path, params={"pageSize": 100, **params})
    if r.status_code != 200:
        raise SystemExit(f"GET {path} -> {r.status_code}: {r.text}")
    return r.json()["data"]


async def upload(api: Api, path: str, name: str, data: dict[str, str]):
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    r = await api.c.post(path, files={"file": (name, pdf, "application/pdf")}, data=data)
    if r.status_code not in (200, 201):
        raise SystemExit(f"POST {path} -> {r.status_code}: {r.text}")
    return r.json()


async def seed_holidays(api: Api) -> int:
    fy = financial_year(TODAY)
    if any(c["financialYear"] == fy for c in await listing(api, "/holiday-calendars")):
        return 0
    cal = await api.post("/holiday-calendars", {"financialYear": fy, "floatingQuota": 2})
    holidays = [
        (date(fy, 4, 14), "Dr. Ambedkar Jayanti", "fixed"),
        (date(fy, 5, 1), "Maharashtra Day", "fixed"),
        (date(fy, 8, 15), "Independence Day", "fixed"),
        (date(fy, 10, 2), "Gandhi Jayanti", "fixed"),
        (date(fy, 11, 8), "Diwali", "fixed"),
        (date(fy, 12, 25), "Christmas", "fixed"),
        (date(fy + 1, 1, 1), "New Year's Day", "fixed"),
        (date(fy + 1, 1, 26), "Republic Day", "fixed"),
        (date(fy, 9, 14), "Ganesh Chaturthi", "floating"),
        (date(fy + 1, 3, 4), "Holi", "floating"),
        (date(fy + 1, 3, 21), "Eid al-Fitr", "floating"),
    ]
    for day, name, kind in holidays:
        body = {"name": name, "date": day.isoformat(), "type": kind}
        if kind == "floating":
            body["description"] = "Floating holiday; date indicative"
        await api.post(f"/holiday-calendars/{cal['id']}/holidays", body)
    await api.patch(f"/holiday-calendars/{cal['id']}", {"status": "published"})
    # next year: a draft copy (only people with holidays:update see it)
    await api.post("/holiday-calendars", {"financialYear": fy + 1, "floatingQuota": 2,
                                          "copyFromFinancialYear": fy})
    return len(holidays)


async def seed_portal_employee(api: Api, acting: Acting) -> str | None:
    """Aditya H: employee record + Employee-role login + data for every portal screen."""
    people = {p["employeeCode"]: p for p in await listing(api, "/employees")}
    if PORTAL_EMPLOYEE_CODE in people:
        return None
    dept = (await listing(api, "/departments", search="Engineering"))[0]["id"]
    team = (await listing(api, "/teams", search="Platform"))[0]["id"]
    skills = {s["name"]: s["id"] for s in await listing(api, "/skills")}
    anniversary = TODAY + timedelta(days=4)
    emp = await api.post("/employees", {
        "employeeCode": PORTAL_EMPLOYEE_CODE, "firstName": "Aditya", "lastName": "H",
        "email": PORTAL_EMAIL, "phone": "+91 98000 10009", "title": "Software Engineer",
        "role": "Developer", "departmentId": dept, "teamId": team,
        "managerId": people["E-1002"]["id"], "location": "Pune", "currency": "INR",
        "joinDate": years_back(anniversary, 2).isoformat(),
        "birthday": years_back(TODAY + timedelta(days=12), 28).isoformat(),
        "workMode": "hybrid", "experience": 4, "currentSalary": 1600000,
        "skillIds": [skills[s] for s in ("Python", "FastAPI", "PostgreSQL") if s in skills],
        "currentProject": "Billing platform", "gender": "Male", "nationality": "Indian",
    })
    eid = emp["id"]
    await api.post("/users", {
        "username": PORTAL_USERNAME, "name": "Aditya H", "email": PORTAL_EMAIL,
        "roleId": "role_employee", "password": DEMO_PASSWORD, "employeeId": eid,
        "mustChangePassword": False,
    })
    uid = await acting.user_of_employee(eid)

    # HR documents: one shared with the employee, one HR-only
    await upload(api, f"/employees/{eid}/documents", "offer-letter.pdf",
                 {"type": "Offer Letter", "name": "Offer letter", "sharedWithEmployee": "true"})
    await upload(api, f"/employees/{eid}/documents", "contract.pdf",
                 {"type": "Contract", "name": "Employment contract (HR copy)", "sharedWithEmployee": "false"})
    # Ananya (the demo `engineer` login) gets a shared document too
    ananya = people["E-1003"]["id"]
    await upload(api, f"/employees/{ananya}/documents", "offer-letter.pdf",
                 {"type": "Offer Letter", "name": "Offer letter", "sharedWithEmployee": "true"})

    with acting.as_employee(uid):  # everything below is done by Aditya himself
        await api.post("/me/emergency-contacts",
                       {"name": "Meena H", "relationship": "Mother", "phone": "+91 98000 20001"})
        await api.patch("/me/profile", {"city": "Pune", "state": "Maharashtra", "country": "India",
                                        "postalCode": "411001", "maritalStatus": "Single"})
        await upload(api, "/me/documents", "id-proof.pdf", {"type": "ID Proof", "name": "Aadhaar card"})
        vpn = await api.post("/me/tickets", {
            "subject": "VPN profile not working on new laptop", "type": "Access", "priority": "High",
            "description": "The VPN client rejects my credentials since the laptop refresh."})
        await api.post("/me/tickets", {
            "subject": "Request an external monitor", "type": "Asset", "priority": "Low",
            "description": "Working hybrid; need a second monitor for the office desk."})
    await api.post(f"/tickets/{vpn['id']}/comments", {"message": "Reset your VPN profile, please retry."})
    await api.patch(f"/tickets/{vpn['id']}", {"status": "Resolved"})
    with acting.as_employee(uid):
        await api.post(f"/me/tickets/{vpn['id']}/rating", {"satisfaction": 4})
    return eid


async def provision_logins(api: Api) -> int:
    """Create logins for every employee without one (also exercises POST /users/provision)."""
    preview = await api.post("/users/provision", {"dryRun": True})
    if not preview["created"]:
        return 0
    done = await api.post("/users/provision", {})
    return len(done["created"])  # one-time passwords are intentionally not printed


QUARTER_GOALS = {
    # employee code: [(kind, title, target, unit, weight, progress-to-log)]
    "E-1003": [("kpi", "Cut p95 API latency", 200, "ms", 50, None), ("goal", "Ship billing v2 migration", None, None, 50, 60)],
    "E-1009": [("kpi", "Close backlog bugs", 25, "bugs", 60, 15), ("goal", "Document the billing API", None, None, 40, 30)],
    "E-1004": [("goal", "Launch customer portal beta", None, None, 100, 40)],
    "E-1007": [("kpi", "Resolve tickets within SLA", 95, "%", 100, 88)],
    "E-1005": [("kpi", "Hires closed", 6, "hires", 100, 4)],
}


async def seed_goals(api: Api, acting: Acting, codes: dict[str, str], cycle_id: str,
                     finish: bool = False) -> int:
    n = 0
    for code, goals in QUARTER_GOALS.items():
        if finish and code == "E-1004":  # joined after the closed period
            continue
        for kind, title, target, unit, weight, progress in goals:
            body = {"employeeId": codes[code], "cycleId": cycle_id, "kind": kind, "title": title,
                    "weight": weight, "dueDate": d(20)}
            if target:
                body |= {"targetValue": target, "unit": unit}
            goal = await api.post("/goals", body)
            n += 1
            if progress is None:
                continue
            value = {"progress": progress} if target is None else {"value": target * progress / 100}
            await api.post(f"/goals/{goal['id']}/updates", {**value, "note": "Progress update"})
            if finish:
                if target is None:
                    await api.post(f"/goals/{goal['id']}/updates", {"progress": 100, "note": "Done"})
                else:
                    await api.post(f"/goals/{goal['id']}/updates", {"value": target, "note": "Target reached"})
                await api.patch(f"/goals/{goal['id']}", {"status": "completed"})
    return n


async def run_appraisal(api: Api, acting: Acting, a: dict, upto: str, idx: int) -> None:
    """Take one appraisal through `self` / `manager` / `final`, acting as the real people."""
    aid, detail = a["id"], await api.call("GET", f"/appraisals/{a['id']}")
    items = detail["items"]
    self_user = await acting.user_of_employee(a["employeeId"])
    mgr_user = await acting.user_of_employee(a["managerId"])
    if self_user is None:
        raise SystemExit(f"{a['employee']['name']} has no login; run the provisioning step first")
    with acting.as_employee(self_user):
        await api.put(f"/appraisals/{aid}/self", {
            "summary": "Delivered the planned work this period and picked up extra responsibilities.",
            "items": [{"id": it["id"], "score": (3, 4, 5, 4, 3)[(idx + i) % 5],
                       "comment": "Met the expectations set for this item."} for i, it in enumerate(items)]})
        await api.post(f"/appraisals/{aid}/self/submit")
    if upto == "self":
        return
    override = {"overrideRating": 4.0, "overrideReason": "Strong cross-team impact not captured by items"} if idx == 2 else {}
    with acting.as_employee(mgr_user):  # no manager on record -> HR (superadmin) evaluates
        await api.put(f"/appraisals/{aid}/manager", {
            "summary": "Reliable, good collaboration; keep growing ownership of larger work.",
            "items": [{"id": it["id"], "score": (3, 4, 4, 5, 3)[(idx * 2 + i) % 5],
                       "comment": "Good delivery against the target."} for i, it in enumerate(items)],
            **override})
        await api.post(f"/appraisals/{aid}/manager/submit")
    if upto == "manager":
        return
    await api.post(f"/appraisals/{aid}/finalize")


async def seed_appraisals(api: Api, acting: Acting) -> int:
    existing = {c["name"] for c in await listing(api, "/appraisal-cycles")}
    codes = {p["employeeCode"]: p["id"] for p in await listing(api, "/employees")}
    created = 0

    # -- last half-year: fully reviewed and released (history + reports) --
    y = TODAY.year
    hs, he, hname = ((date(y, 1, 1), date(y, 6, 30), f"H1 {y} Half-Yearly Review") if TODAY.month > 6
                     else (date(y - 1, 7, 1), date(y - 1, 12, 31), f"H2 {y - 1} Half-Yearly Review"))
    if hname not in existing:
        # due dates start in the future so people can still submit, and move into the past before closing
        cyc = await api.post("/appraisal-cycles", {
            "name": hname, "type": "half_yearly", "periodStart": hs.isoformat(), "periodEnd": he.isoformat(),
            "selfDue": d(30), "managerDue": d(45)})
        await seed_goals(api, acting, codes, cyc["id"], finish=True)
        await api.post(f"/appraisal-cycles/{cyc['id']}/launch")
        for i, a in enumerate(await listing(api, "/appraisals", cycleId=cyc["id"])):
            await run_appraisal(api, acting, a, "final", i)
        await api.patch(f"/appraisal-cycles/{cyc['id']}", {
            "selfDue": (he + timedelta(days=14)).isoformat(), "managerDue": (he + timedelta(days=28)).isoformat()})
        await api.post(f"/appraisal-cycles/{cyc['id']}/close")
        await api.post(f"/appraisal-cycles/{cyc['id']}/release")
        created += 1

    # -- current quarter: open, with appraisals in every stage --
    q = (TODAY.month - 1) // 3
    qs = date(y, 3 * q + 1, 1)
    qe = (date(y, 3 * q + 4, 1) if q < 3 else date(y + 1, 1, 1)) - timedelta(days=1)
    qname = f"Q{q + 1} {y} Quarterly Review"
    if qname not in existing:
        cyc = await api.post("/appraisal-cycles", {
            "name": qname, "type": "quarterly", "periodStart": qs.isoformat(), "periodEnd": qe.isoformat(),
            "selfDue": d(10), "managerDue": d(20)})
        await seed_goals(api, acting, codes, cyc["id"])
        # Aditya and Karan propose a goal each: Rahul has two goals to approve
        for code, title in (("E-1009", "Learn Kubernetes basics"), ("E-1004", "Improve portal accessibility")):
            uid = await acting.user_of_employee(codes[code])
            with acting.as_employee(uid):
                await api.post("/goals", {"cycleId": cyc["id"], "kind": "goal", "title": title, "weight": 0})
        await api.post(f"/appraisal-cycles/{cyc['id']}/launch")
        by_code = {v: k for k, v in codes.items()}
        stage = {"E-1006": "final", "E-1007": "manager", "E-1004": "self", "E-1005": "self"}
        for i, a in enumerate(await listing(api, "/appraisals", cycleId=cyc["id"])):
            upto = stage.get(by_code[a["employeeId"]])
            if upto:
                await run_appraisal(api, acting, a, upto, i)
        created += 1
    return created


async def seed_features(api: Api, acting: Acting) -> dict[str, int]:
    n: dict[str, int] = {}
    n["holidays"] = await seed_holidays(api)
    n["portal employee"] = 1 if await seed_portal_employee(api, acting) else 0
    n["new logins"] = await provision_logins(api)
    n["appraisal cycles"] = await seed_appraisals(api, acting)
    return n


async def main() -> None:
    s = get_settings()
    if not s.is_development:
        raise SystemExit(f"Refusing to load demo data: ENV={s.env!r} (must be 'development').")

    # Act as a principal holding every permission, without touching real accounts.
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.core.permissions import SUPER_ADMIN_ROLE_ID
    from app.models.user import User

    async with SessionLocal() as db:
        found = (await db.execute(select(User.id).where(User.username == "superadmin"))).first()
    if found is None:
        raise SystemExit("Superadmin not found: run `alembic upgrade head` first.")
    admin_id = found[0]

    acting = Acting(CurrentUser(
        id=admin_id, username="superadmin", name="Super Admin", role="Super Admin",
        permissions=list(ALL_PERMISSIONS), must_change_password=False, role_id=SUPER_ADMIN_ROLE_ID,
    ))
    app.dependency_overrides[get_current_user] = acting
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://demo/api/v1", timeout=120) as client:
        api = Api(client)
        existing = (await client.get("/departments", params={"search": "Engineering"})).json()
        if existing.get("data"):
            print("Base demo data already present (department 'Engineering' exists); skipping it.")
            counts = {}
        else:
            counts = await seed(api)
        # Holidays, appraisals and self-service have their own checks, so they also load on an
        # already-seeded database and are skipped once present.
        counts |= await seed_features(api, acting)
    print("Demo data loaded:")
    for k, v in counts.items():
        print(f"  {k:<18}{v}")
    print(f"\nLogins (password {DEMO_PASSWORD}): hr.manager, recruiter, it.support, engineer, viewer, "
          f"{PORTAL_USERNAME} ({PORTAL_EMAIL})")


if __name__ == "__main__":
    asyncio.run(main())
