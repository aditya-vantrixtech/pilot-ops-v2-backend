"""Column definitions for CSV export. Headers are also the accepted import headers (round-trip)."""

from collections.abc import Callable

Column = tuple[str, Callable]


def _name(ref):
    return ref.name if ref else ""


EMPLOYEES: list[Column] = [
    ("Employee Code", lambda e: e.employee_code),
    ("First Name", lambda e: e.first_name),
    ("Last Name", lambda e: e.last_name),
    ("Email", lambda e: e.email),
    ("Phone", lambda e: e.phone),
    ("Birthday", lambda e: e.birthday),
    ("Gender", lambda e: e.gender),
    ("Nationality", lambda e: e.nationality),
    ("Marital Status", lambda e: e.marital_status),
    ("Blood Group", lambda e: e.blood_group),
    ("Address", lambda e: e.address),
    ("City", lambda e: e.city),
    ("State", lambda e: e.state),
    ("Country", lambda e: e.country),
    ("Postal Code", lambda e: e.postal_code),
    ("Title", lambda e: e.title),
    ("Role", lambda e: e.role),
    ("Department", lambda e: _name(e.department)),
    ("Team", lambda e: _name(e.team)),
    ("Manager", lambda e: _name(e.manager)),
    ("Status", lambda e: e.status),
    ("Employment Type", lambda e: e.employment_type),
    ("Work Mode", lambda e: e.work_mode),
    ("Join Date", lambda e: e.join_date),
    ("Work Anniversary", lambda e: e.work_anniversary),
    ("Location", lambda e: e.location),
    ("Current Project", lambda e: e.current_project),
    ("Experience", lambda e: e.experience),
    ("Current Salary", lambda e: e.current_salary),
    ("Currency", lambda e: e.currency),
    ("Notice Period", lambda e: e.notice_period),
    ("Skills", lambda e: [s.name for s in e.skills]),
    ("Expertise Tags", lambda e: e.expertise_tags or []),
    ("Certifications", lambda e: e.certifications or []),
]

ASSETS: list[Column] = [
    ("Name", lambda a: a.name),
    ("Serial Number", lambda a: a.serial_number),
    ("Category", lambda a: a.category),
    ("Brand", lambda a: a.brand),
    ("Model", lambda a: a.model),
    ("Status", lambda a: a.status),
    ("Assigned To", lambda a: _name(a.assigned_to)),
    ("Location", lambda a: a.location),
    ("Purchase Date", lambda a: a.purchase_date),
    ("Warranty Expiry", lambda a: a.warranty_expiry),
]

CANDIDATES: list[Column] = [
    ("First Name", lambda c: c.first_name),
    ("Last Name", lambda c: c.last_name),
    ("Email", lambda c: c.email),
    ("Phone", lambda c: c.phone),
    ("Current Company", lambda c: c.current_company),
    ("Designation", lambda c: c.designation),
    ("Experience", lambda c: c.experience),
    ("Notice Period (days)", lambda c: c.notice_period),
    ("Current CTC", lambda c: c.current_ctc),
    ("Expected CTC", lambda c: c.expected_ctc),
    ("Location", lambda c: c.location),
    ("Job", lambda c: _name(c.job)),
    ("Skills", lambda c: [s.name for s in c.skills]),
    ("Status", lambda c: c.status),
    ("Source", lambda c: c.source),
    ("Recruiter", lambda c: _name(c.recruiter)),
    ("Reference", lambda c: _name(c.reference)),
    ("Applied On", lambda c: c.created_at),
]

JOBS: list[Column] = [
    ("Title", lambda j: j.title),
    ("Client", lambda j: _name(j.client)),
    ("Department", lambda j: _name(j.department)),
    ("Employment Type", lambda j: j.employment_type),
    ("Experience", lambda j: j.experience),
    ("Location", lambda j: j.location),
    ("Work Mode", lambda j: j.work_mode),
    ("Vacancies", lambda j: j.vacancies),
    ("Status", lambda j: j.status),
    ("Skills", lambda j: [s.name for s in j.skills]),
    ("Posted Date", lambda j: j.posted_date),
    ("Closing Date", lambda j: j.closing_date),
    ("Applicants", lambda j: j.applicant_count),
]

TICKETS: list[Column] = [
    ("Ticket ID", lambda t: t.id),
    ("Subject", lambda t: t.subject),
    ("Description", lambda t: t.description),
    ("Type", lambda t: t.type),
    ("Priority", lambda t: t.priority),
    ("Status", lambda t: t.status),
    ("Requester", lambda t: _name(t.requester)),
    ("Assignee", lambda t: _name(t.assignee)),
    ("Department", lambda t: _name(t.department)),
    ("Created At", lambda t: t.created_at),
    ("Due At", lambda t: t.due_at),
    ("SLA Status", lambda t: t.sla_status),
    ("Satisfaction", lambda t: t.satisfaction),
]

SKILLS: list[Column] = [
    ("Name", lambda s: s.name),
    ("Category", lambda s: s.category),
    ("Description", lambda s: s.description),
    ("Aliases", lambda s: s.aliases),
    ("Status", lambda s: s.status),
    ("Candidates", lambda s: s.candidate_count),
    ("Jobs", lambda s: s.job_count),
]

CLIENTS: list[Column] = [
    ("Name", lambda c: c.name),
    ("Industry", lambda c: c.industry),
    ("Website", lambda c: c.website),
    ("Description", lambda c: c.description),
    ("Locations", lambda c: c.locations),
    ("Emails", lambda c: c.emails),
    ("Phone Numbers", lambda c: c.phone_numbers),
    ("Contact Person", lambda c: c.contact_person),
    ("Status", lambda c: c.status),
    ("Jobs", lambda c: c.job_count),
    ("Candidates", lambda c: c.candidate_count),
]
