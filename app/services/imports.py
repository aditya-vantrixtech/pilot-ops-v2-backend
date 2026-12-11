"""CSV import. Rows use human-readable names (department, manager, skills...), not ids.

All-or-nothing: every row is validated first; if any row has a problem nothing is written and the
report lists every problem with its spreadsheet row number. `dry_run` validates without writing.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.asset import Asset, AssetAssignment
from app.models.employee import Employee, Probation
from app.models.org import Department, Team
from app.models.recruitment import Client
from app.models.skill import Skill
from app.schemas.asset import AssetIn
from app.schemas.data_transfer import ImportReport, RowError
from app.schemas.employee import EmployeeIn
from app.schemas.recruitment import ClientIn, SkillIn
from app.services.csv_io import norm, split_list

Rows = list[tuple[int, dict[str, str]]]

_DATE_ERRORS = {"date_parsing", "date_from_datetime_parsing", "date_type", "date_from_datetime_inexact"}


@dataclass
class Collector:
    errors: list[RowError] = field(default_factory=list)
    bad_rows: set[int] = field(default_factory=set)

    def add(self, row: int, column: str | None, message: str) -> None:
        self.errors.append(RowError(row=row, field=column, message=message))
        self.bad_rows.add(row)

    def pydantic(
        self, row: int, exc: ValidationError, header_of: dict[str, str], skip: frozenset[str] = frozenset()
    ) -> None:
        for e in exc.errors():
            key = str(e["loc"][0]) if e["loc"] else ""
            if key in skip:
                continue
            msg = "must be a date in YYYY-MM-DD format" if e["type"] in _DATE_ERRORS else e["msg"]
            self.add(row, header_of.get(key, key or None), msg)

    def report(self, total: int, created: int, dry_run: bool) -> ImportReport:
        self.errors.sort(key=lambda e: e.row)
        return ImportReport(
            dry_run=dry_run,
            total=total,
            valid=total - len(self.bad_rows),
            created=created,
            errors=self.errors,
        )


def _canon(value: str, options: list[str]) -> str:
    """Match case-insensitively to a canonical option; unknown values pass through to be rejected."""
    low = value.strip().lower()
    return next((o for o in options if o.lower() == low), value)


def _payload(row: dict[str, str], fields: list[tuple[str, str]]) -> dict[str, str]:
    out = {}
    for header, key in fields:
        v = row.get(norm(header), "")
        if v != "":
            out[key] = v
    return out


class People:
    """Find an employee by employee code, email or full name (unambiguous matches only)."""

    def __init__(self) -> None:
        self._by_key: dict[str, set] = {}

    def add(self, ref, code: str | None, email: str | None, name: str | None) -> None:
        for k in (code, email, name):
            if k and k.strip():
                self._by_key.setdefault(k.strip().lower(), set()).add(ref)

    def resolve(self, token: str):
        """-> (ref, error). `ref` is whatever was passed to add()."""
        hits = self._by_key.get(token.strip().lower(), set())
        if len(hits) == 1:
            return next(iter(hits)), None
        if not hits:
            return None, f"no employee matches '{token}' (use employee code, email or full name)"
        return None, f"'{token}' matches more than one employee; use the employee code or email"


# ---- employees ----------------------------------------------------------------
EMPLOYEE_REQUIRED = [
    "Employee Code", "First Name", "Last Name", "Email", "Title", "Role", "Department", "Team", "Join Date",
]
EMPLOYEE_FIELDS = [
    ("Employee Code", "employeeCode"), ("First Name", "firstName"), ("Last Name", "lastName"),
    ("Email", "email"), ("Phone", "phone"), ("Birthday", "birthday"), ("Gender", "gender"),
    ("Nationality", "nationality"), ("Marital Status", "maritalStatus"), ("Blood Group", "bloodGroup"),
    ("Address", "address"), ("City", "city"), ("State", "state"), ("Country", "country"),
    ("Postal Code", "postalCode"), ("Title", "title"), ("Role", "role"), ("Status", "status"),
    ("Employment Type", "employmentType"), ("Work Mode", "workMode"), ("Join Date", "joinDate"),
    ("Work Anniversary", "workAnniversary"), ("Location", "location"),
    ("Current Project", "currentProject"), ("Experience", "experience"),
    ("Current Salary", "currentSalary"), ("Currency", "currency"), ("Notice Period", "noticePeriod"),
]
EMPLOYEE_HEADER_OF = {k: h for h, k in EMPLOYEE_FIELDS} | {
    "departmentId": "Department", "teamId": "Team", "managerId": "Manager",
    "expertiseTags": "Expertise Tags", "certifications": "Certifications",
}


async def import_employees(db: AsyncSession, rows: Rows, dry_run: bool) -> ImportReport:
    c = Collector()
    deps = {d.name.lower(): d.id for d in (await db.execute(select(Department))).scalars()}
    teams = {(t.department_id, t.name.lower()): t.id for t in (await db.execute(select(Team))).scalars()}
    skills = {s.name.lower(): s.id for s in (await db.execute(select(Skill))).scalars()}

    people = People()
    codes: set[str] = set()
    emails: set[str] = set()
    q = select(Employee.id, Employee.employee_code, Employee.email, Employee.first_name, Employee.last_name)
    for id_, code, email, first, last in (await db.execute(q)).all():
        people.add(("db", id_), code, email, f"{first} {last}")
        codes.add(code.lower())
        emails.add(email.lower())

    parsed: list[dict] = []  # one per row: {row, data, skill_ids, manager}
    seen_codes: dict[str, int] = {}
    seen_emails: dict[str, int] = {}
    for n, r in rows:
        p = _payload(r, EMPLOYEE_FIELDS)
        for key, options in (
            ("status", ["active", "onboarding", "offboarding", "probation", "inactive"]),
            ("employmentType", ["full-time", "part-time", "contract", "intern"]),
            ("workMode", ["office", "hybrid", "remote"]),
        ):
            if key in p:
                p[key] = _canon(p[key], options)
        for header, key in (("Expertise Tags", "expertiseTags"), ("Certifications", "certifications")):
            if r.get(norm(header)):
                p[key] = split_list(r[norm(header)])

        dep_name, team_name = r.get("department", ""), r.get("team", "")
        dep_id = deps.get(dep_name.lower()) if dep_name else None
        if dep_name and dep_id is None:
            c.add(n, "Department", f"unknown department '{dep_name}'")
        team_id = teams.get((dep_id, team_name.lower())) if (dep_id and team_name) else None
        if dep_id and team_name and team_id is None:
            c.add(n, "Team", f"no team '{team_name}' in department '{dep_name}'")
        p["departmentId"], p["teamId"] = dep_id or "-", team_id or "-"

        skill_ids: list[str] = []
        for name in split_list(r.get("skills")):
            sid = skills.get(name.lower())
            if sid is None:
                c.add(n, "Skills", f"unknown skill '{name}' (create it first)")
            elif sid not in skill_ids:
                skill_ids.append(sid)
        p["skillIds"] = skill_ids

        data = None
        try:
            data = EmployeeIn.model_validate(p)
        except ValidationError as exc:
            # unresolved department/team were already reported above with a clearer message
            c.pydantic(n, exc, EMPLOYEE_HEADER_OF, skip=frozenset({"departmentId", "teamId"}))

        code, email = p.get("employeeCode", ""), p.get("email", "").lower()
        if code:
            if code.lower() in codes:
                c.add(n, "Employee Code", f"employee code '{code}' already exists")
            elif code.lower() in seen_codes:
                c.add(n, "Employee Code", f"duplicate of row {seen_codes[code.lower()]} in this file")
            seen_codes.setdefault(code.lower(), n)
        if email:
            if email in emails:
                c.add(n, "Email", f"email '{email}' already exists")
            elif email in seen_emails:
                c.add(n, "Email", f"duplicate of row {seen_emails[email]} in this file")
            seen_emails.setdefault(email, n)

        idx = len(parsed)
        parsed.append({"row": n, "data": data, "skill_ids": skill_ids, "manager": r.get("manager", ""), "idx": idx})
        people.add(("row", idx), p.get("employeeCode"), p.get("email"), f"{p.get('firstName', '')} {p.get('lastName', '')}")

    for item in parsed:  # managers may be existing employees or other rows of this file
        item["manager_ref"] = None
        if not item["manager"]:
            continue
        ref, err = people.resolve(item["manager"])
        if err:
            c.add(item["row"], "Manager", err)
        elif ref == ("row", item["idx"]):
            c.add(item["row"], "Manager", "an employee cannot be their own manager")
        else:
            item["manager_ref"] = ref

    if c.errors or dry_run:
        return c.report(len(rows), 0, dry_run)

    skill_objs = {s.id: s for s in (await db.execute(select(Skill))).scalars()}
    created: list[Employee] = []
    for item in parsed:
        data: EmployeeIn = item["data"]
        emp = Employee(**data.model_dump(exclude={"skill_ids", "manager_id"}))
        emp.skills = [skill_objs[i] for i in item["skill_ids"]]
        db.add(emp)
        created.append(emp)
    await db.flush()
    for item, emp in zip(parsed, created, strict=True):
        db.add(Probation(employee_id=emp.id, is_on_probation=emp.status == "probation"))
        ref = item["manager_ref"]
        if ref:
            emp.manager_id = ref[1] if ref[0] == "db" else created[ref[1]].id
    await db.commit()
    return c.report(len(rows), len(created), dry_run)


# ---- assets ---------------------------------------------------------------------
ASSET_REQUIRED = ["Name", "Serial Number", "Category", "Purchase Date", "Warranty Expiry"]
ASSET_FIELDS = [
    ("Name", "name"), ("Serial Number", "serialNumber"), ("Category", "category"), ("Brand", "brand"),
    ("Model", "model"), ("Status", "status"), ("Location", "location"),
    ("Purchase Date", "purchaseDate"), ("Warranty Expiry", "warrantyExpiry"),
]
ASSET_HEADER_OF = {k: h for h, k in ASSET_FIELDS} | {"assignedToId": "Assigned To"}


async def import_assets(db: AsyncSession, rows: Rows, dry_run: bool, user_id: str) -> ImportReport:
    c = Collector()
    people = People()
    inactive: set[str] = set()
    q = select(Employee.id, Employee.employee_code, Employee.email, Employee.first_name, Employee.last_name, Employee.status)
    for id_, code, email, first, last, status in (await db.execute(q)).all():
        people.add(id_, code, email, f"{first} {last}")
        if status == "inactive":
            inactive.add(id_)
    serials = {s.lower() for s in (await db.execute(select(Asset.serial_number))).scalars()}

    parsed: list[tuple[AssetIn, str | None]] = []
    seen: dict[str, int] = {}
    for n, r in rows:
        p = _payload(r, ASSET_FIELDS)
        if "status" in p:
            p["status"] = _canon(p["status"], ["Assigned", "Available", "In Repair", "Retired"])
        assignee = None
        token = r.get("assigned to", "")
        if token:
            assignee, err = people.resolve(token)
            if err:
                c.add(n, "Assigned To", err)
            elif assignee in inactive:
                c.add(n, "Assigned To", "employee is inactive")
            p["assignedToId"] = assignee or "-"
        try:
            data = AssetIn.model_validate(p)
        except ValidationError as exc:
            c.pydantic(n, exc, ASSET_HEADER_OF)
            continue
        if data.status == "Assigned" and not token:
            c.add(n, "Assigned To", "required when Status is Assigned")
        if token and data.status in ("Retired", "In Repair"):
            c.add(n, "Status", f"cannot be {data.status} while assigned")
        s = data.serial_number.lower()
        if s in serials:
            c.add(n, "Serial Number", f"serial number '{data.serial_number}' already exists")
        elif s in seen:
            c.add(n, "Serial Number", f"duplicate of row {seen[s]} in this file")
        seen.setdefault(s, n)
        parsed.append((data, assignee))

    if c.errors or dry_run:
        return c.report(len(rows), 0, dry_run)

    now = datetime.now(UTC)
    for data, assignee in parsed:
        asset = Asset(
            **data.model_dump(exclude={"assigned_to_id", "status"}),
            status="Assigned" if assignee else data.status,
            assigned_to_id=assignee,
        )
        db.add(asset)
        await db.flush()
        if assignee:
            db.add(AssetAssignment(asset_id=asset.id, employee_id=assignee, assigned_at=now, assigned_by_id=user_id))
    await db.commit()
    return c.report(len(rows), len(parsed), dry_run)


# ---- skills ---------------------------------------------------------------------
SKILL_REQUIRED = ["Name"]
SKILL_HEADER_OF = {"name": "Name", "category": "Category", "description": "Description", "aliases": "Aliases", "status": "Status"}


async def import_skills(db: AsyncSession, rows: Rows, dry_run: bool) -> ImportReport:
    c = Collector()
    names = {n.lower() for n in (await db.execute(select(Skill.name))).scalars()}
    parsed: list[SkillIn] = []
    seen: dict[str, int] = {}
    for n, r in rows:
        p = _payload(r, [("Name", "name"), ("Category", "category"), ("Description", "description")])
        if r.get("aliases"):
            p["aliases"] = split_list(r["aliases"])
        if r.get("status"):
            p["status"] = _canon(r["status"], ["Active", "Inactive"])
        try:
            data = SkillIn.model_validate(p)
        except ValidationError as exc:
            c.pydantic(n, exc, SKILL_HEADER_OF)
            continue
        key = data.name.strip().lower()
        if key in names:
            c.add(n, "Name", f"skill '{data.name}' already exists")
        elif key in seen:
            c.add(n, "Name", f"duplicate of row {seen[key]} in this file")
        seen.setdefault(key, n)
        parsed.append(data)

    if c.errors or dry_run:
        return c.report(len(rows), 0, dry_run)
    db.add_all(Skill(**d.model_dump()) for d in parsed)
    await db.commit()
    return c.report(len(rows), len(parsed), dry_run)


# ---- clients --------------------------------------------------------------------
CLIENT_REQUIRED = ["Name"]
CLIENT_HEADER_OF = {
    "name": "Name", "industry": "Industry", "website": "Website", "description": "Description",
    "locations": "Locations", "emails": "Emails", "phoneNumbers": "Phone Numbers",
    "contactPerson": "Contact Person", "status": "Status",
}


async def import_clients(db: AsyncSession, rows: Rows, dry_run: bool) -> ImportReport:
    c = Collector()
    names = {n.lower() for n in (await db.execute(select(Client.name))).scalars()}
    parsed: list[ClientIn] = []
    seen: dict[str, int] = {}
    for n, r in rows:
        p = _payload(
            r,
            [("Name", "name"), ("Industry", "industry"), ("Website", "website"),
             ("Description", "description"), ("Contact Person", "contactPerson")],
        )
        for header, key in (("Locations", "locations"), ("Emails", "emails"), ("Phone Numbers", "phoneNumbers")):
            if r.get(norm(header)):
                p[key] = split_list(r[norm(header)])
        if r.get("status"):
            p["status"] = _canon(r["status"], ["Active", "Inactive"])
        try:
            data = ClientIn.model_validate(p)
        except ValidationError as exc:
            c.pydantic(n, exc, CLIENT_HEADER_OF)
            continue
        key = data.name.strip().lower()
        if key in names:
            c.add(n, "Name", f"client '{data.name}' already exists")
        elif key in seen:
            c.add(n, "Name", f"duplicate of row {seen[key]} in this file")
        seen.setdefault(key, n)
        parsed.append(data)

    if c.errors or dry_run:
        return c.report(len(rows), 0, dry_run)
    db.add_all(Client(**d.model_dump()) for d in parsed)
    await db.commit()
    return c.report(len(rows), len(parsed), dry_run)
