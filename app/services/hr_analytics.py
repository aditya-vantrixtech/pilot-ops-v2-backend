"""HR analytics: headcount trend, attrition, workforce mix, onboarding progress, probation tracker."""

import statistics
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from app.api.deps import ListParams
from app.models.employee import Employee, Probation
from app.models.org import Department
from app.schemas.analytics import (
    AttrDepartmentRow,
    Attrition,
    AttrTenureBand,
    HeadcountMonth,
    HeadcountSummary,
    HeadcountTrend,
    MixItem,
    OnboardingProgress,
    OnboardingRow,
    OnboardingSummary,
    ProbationRow,
    ProbationSummary,
    ProbationTracker,
    WorkforceMix,
)
from app.schemas.common import PageMeta, Ref

MAX_MONTHS = 60
TENURE_BANDS = [("<1y", 0, 1), ("1-2y", 1, 2), ("2-5y", 2, 5), ("5y+", 5, None)]
EXPERIENCE_BANDS = [("<1 yr", 0, 1), ("1-3 yrs", 1, 3), ("3-5 yrs", 3, 5), ("5-10 yrs", 5, 10), ("10+ yrs", 10, None)]


@dataclass
class HrFilters:
    department_id: str | None = None
    team_id: str | None = None
    location: str | None = None
    employment_type: str | None = None
    date_from: date | None = None
    date_to: date | None = None


def _rate(num: float, den: float) -> float | None:
    return round(num / den, 4) if den else None


def _apply(stmt, f: HrFilters):
    if f.department_id:
        stmt = stmt.where(Employee.department_id == f.department_id)
    if f.team_id:
        stmt = stmt.where(Employee.team_id == f.team_id)
    if f.location:
        stmt = stmt.where(func.lower(Employee.location) == f.location.strip().lower())
    if f.employment_type:
        stmt = stmt.where(Employee.employment_type == f.employment_type)
    return stmt


def _leave_date(join: date, exit_date: date | None, status: str, updated_at) -> date | None:
    """When an employee left: only inactive employees have left. Falls back to the last update for
    records deactivated before exit dates were stored. Never earlier than the join date."""
    if status != "inactive":
        return None
    left = exit_date or updated_at.date()
    return max(left, join)


def _headcount_at(people: list[tuple[date, date | None]], d: date) -> int:
    return sum(1 for join, left in people if join <= d and (left is None or left > d))


def _month_start(d: date) -> date:
    return d.replace(day=1)


def _add_months(d: date, n: int) -> date:
    idx = d.year * 12 + d.month - 1 + n
    return date(idx // 12, idx % 12 + 1, 1)


def default_period(date_from: date | None, date_to: date | None, *, monthly: bool) -> tuple[date, date]:
    end = date_to or date.today()
    start = date_from or (_add_months(_month_start(end), -11) if monthly else end - timedelta(days=364))
    return start, end


async def _people(db: AsyncSession, f: HrFilters, *extra):
    stmt = _apply(
        select(Employee.join_date, Employee.exit_date, Employee.status, Employee.updated_at, *extra), f
    )
    return (await db.execute(stmt)).all()


# ---- headcount trend ------------------------------------------------------------------------
async def headcount_trend(db: AsyncSession, f: HrFilters) -> HeadcountTrend:
    start, end = default_period(f.date_from, f.date_to, monthly=True)
    rows = await _people(db, f)
    people = [(r.join_date, _leave_date(r.join_date, r.exit_date, r.status, r.updated_at)) for r in rows]

    months: list[HeadcountMonth] = []
    cur = _month_start(start)
    while cur <= end:
        nxt = _add_months(cur, 1)
        last = nxt - timedelta(days=1)
        months.append(
            HeadcountMonth(
                month=f"{cur.year:04d}-{cur.month:02d}",
                opening=_headcount_at(people, cur - timedelta(days=1)),
                joiners=sum(1 for j, _ in people if cur <= j <= last),
                leavers=sum(1 for _, lv in people if lv is not None and cur <= lv <= last),
                closing=_headcount_at(people, last),
            )
        )
        cur = nxt
    joiners, leavers = sum(m.joiners for m in months), sum(m.leavers for m in months)
    opening, closing = months[0].opening, months[-1].closing
    return HeadcountTrend(
        date_from=start, date_to=end, months=months,
        summary=HeadcountSummary(
            opening=opening, joiners=joiners, leavers=leavers, closing=closing,
            net_change=closing - opening,
        ),
    )


# ---- attrition ------------------------------------------------------------------------------
async def attrition(db: AsyncSession, f: HrFilters) -> Attrition:
    start, end = default_period(f.date_from, f.date_to, monthly=False)
    rows = await _people(db, f, Employee.department_id)
    people = [
        (r.join_date, _leave_date(r.join_date, r.exit_date, r.status, r.updated_at), r.department_id)
        for r in rows
    ]
    before = start - timedelta(days=1)

    def counts(subset):
        pairs = [(j, lv) for j, lv, _ in subset]
        op, cl = _headcount_at(pairs, before), _headcount_at(pairs, end)
        left = [(j, lv) for j, lv, _ in subset if lv is not None and start <= lv <= end]
        return op, cl, (op + cl) / 2, left

    op, cl, avg, left = counts(people)
    days = (end - start).days + 1
    rate = _rate(len(left), avg)

    names = dict((await db.execute(select(Department.id, Department.name))).all())
    by_dept: dict[str, list] = {}
    for p in people:
        by_dept.setdefault(p[2], []).append(p)
    dept_rows = []
    for did, subset in by_dept.items():
        _, _, d_avg, d_left = counts(subset)
        if d_avg or d_left:
            dept_rows.append(
                AttrDepartmentRow(
                    department=Ref(id=did, name=names.get(did, did)), leavers=len(d_left),
                    average_headcount=round(d_avg, 1), attrition_rate=_rate(len(d_left), d_avg),
                )
            )
    dept_rows.sort(key=lambda r: (-r.leavers, r.department.name.lower()))

    tenures = [(lv - j).days / 365.25 for j, lv in left]
    bands = []
    for label, lo, hi in TENURE_BANDS:
        n = sum(1 for t in tenures if t >= lo and (hi is None or t < hi))
        bands.append(AttrTenureBand(band=label, leavers=n, share=_rate(n, len(tenures))))
    return Attrition(
        date_from=start, date_to=end, opening_headcount=op, closing_headcount=cl,
        average_headcount=round(avg, 1), leavers=len(left), attrition_rate=rate,
        annualized_rate=round(len(left) / avg * 365 / days, 4) if avg else None,
        avg_tenure_at_exit_years=round(statistics.mean(tenures), 1) if tenures else None,
        by_department=dept_rows, by_tenure=bands,
    )


# ---- workforce mix --------------------------------------------------------------------------
def _mix(counter: Counter, total: int, labels: dict[str, str] | None = None, order: list[str] | None = None):
    items = [
        MixItem(id=k if labels else None, label=(labels or {}).get(k, k), count=n, share=_rate(n, total))
        for k, n in counter.items()
    ]
    if order:
        items.sort(key=lambda i: order.index(i.label) if i.label in order else len(order))
    else:
        items.sort(key=lambda i: (-i.count, i.label.lower()))
    return items


async def workforce_mix(db: AsyncSession, f: HrFilters) -> WorkforceMix:
    stmt = _apply(
        select(
            Employee.department_id, Employee.location, Employee.employment_type, Employee.work_mode,
            Employee.gender, Employee.experience,
        ).where(Employee.status != "inactive"),
        f,
    )
    rows = (await db.execute(stmt)).all()
    total = len(rows)
    names = dict((await db.execute(select(Department.id, Department.name))).all())

    def band(exp: float | None) -> str:
        if exp is None:
            return "Unspecified"
        return next(label for label, lo, hi in EXPERIENCE_BANDS if exp >= lo and (hi is None or exp < hi))

    blank = lambda v: (v or "").strip() or "Unspecified"  # noqa: E731
    return WorkforceMix(
        total=total,
        by_department=_mix(Counter(r.department_id for r in rows), total, labels=names),
        by_location=_mix(Counter(blank(r.location) for r in rows), total),
        by_employment_type=_mix(Counter(r.employment_type for r in rows), total),
        by_work_mode=_mix(Counter(blank(r.work_mode) for r in rows), total),
        by_gender=_mix(Counter(blank(r.gender) for r in rows), total),
        by_experience=_mix(
            Counter(band(r.experience) for r in rows), total,
            order=[b for b, _, _ in EXPERIENCE_BANDS] + ["Unspecified"],
        ),
    )


# ---- onboarding / offboarding ---------------------------------------------------------------
def _sort_and_page(data: list, params: ListParams, keys: dict[str, Callable], default: list[str]):
    spec = [k.strip() for k in params.sort.split(",") if k.strip()]
    spec = [k for k in spec if k.lstrip("-+") in keys] or default
    for key in reversed(spec):  # stable multi-key sort
        data.sort(key=keys[key.lstrip("-+")], reverse=key.startswith("-"))
    start = (params.page - 1) * params.page_size
    return data[start : start + params.page_size], PageMeta(
        page=params.page, page_size=params.page_size, total=len(data)
    )


async def onboarding_progress(
    db: AsyncSession, f: HrFilters, status: str | None, params: ListParams
) -> OnboardingProgress:
    stmt = _apply(
        select(Employee)
        .where(Employee.status.in_([status] if status else ["onboarding", "offboarding"]))
        .options(
            joinedload(Employee.department),
            selectinload(Employee.onboarding_tasks),
            selectinload(Employee.offboarding_steps),
        ),
        f,
    )
    if params.search and params.search.strip():
        term = f"%{params.search.strip()}%"
        stmt = stmt.where(or_(Employee.first_name.ilike(term), Employee.last_name.ilike(term)))
    emps = (await db.execute(stmt)).scalars().all()

    today = date.today()
    data: list[OnboardingRow] = []
    for e in emps:
        tasks, steps = e.onboarding_tasks, e.offboarding_steps
        done = sum(1 for t in tasks if t.completed)
        data.append(
            OnboardingRow(
                employee=Ref(id=e.id, name=e.name), department=Ref(id=e.department_id, name=e.department.name),
                status=e.status, join_date=e.join_date, exit_date=e.exit_date,
                tasks_total=len(tasks), tasks_completed=done,
                tasks_overdue=sum(1 for t in tasks if not t.completed and t.due_date and t.due_date < today),
                progress=_rate(done, len(tasks)),
                steps_total=len(steps),
                steps_completed=sum(1 for s in steps if s.status == "completed"),
                steps_in_progress=sum(1 for s in steps if s.status == "in-progress"),
                steps_pending=sum(1 for s in steps if s.status == "pending"),
            )
        )
    summary = OnboardingSummary(
        onboarding_employees=sum(1 for d in data if d.status == "onboarding"),
        offboarding_employees=sum(1 for d in data if d.status == "offboarding"),
        tasks_total=sum(d.tasks_total for d in data), tasks_completed=sum(d.tasks_completed for d in data),
        tasks_overdue=sum(d.tasks_overdue for d in data),
        steps_total=sum(d.steps_total for d in data), steps_completed=sum(d.steps_completed for d in data),
    )
    keys = {
        "employeeName": lambda d: d.employee.name.lower(), "joinDate": lambda d: d.join_date,
        "tasksOverdue": lambda d: d.tasks_overdue, "progress": lambda d: d.progress or 0,
        "status": lambda d: d.status,
    }
    page, meta = _sort_and_page(data, params, keys, ["-tasksOverdue", "employeeName"])
    return OnboardingProgress(data=page, meta=meta, summary=summary)


# ---- probation ------------------------------------------------------------------------------
async def probation_tracker(
    db: AsyncSession, f: HrFilters, status: str | None, window_days: int, params: ListParams
) -> ProbationTracker:
    stmt = _apply(
        select(Probation, Employee)
        .join(Employee, Employee.id == Probation.employee_id)
        .where(Probation.is_on_probation.is_(True), Employee.status != "inactive")
        .options(joinedload(Employee.department)),
        f,
    )
    if status:
        stmt = stmt.where(Probation.status == status)
    if params.search and params.search.strip():
        term = f"%{params.search.strip()}%"
        stmt = stmt.where(or_(Employee.first_name.ilike(term), Employee.last_name.ilike(term)))
    rows = (await db.execute(stmt)).unique().all()

    today = date.today()
    horizon = today + timedelta(days=window_days)
    data: list[ProbationRow] = []
    for p, e in rows:
        open_ = p.status != "confirmed"
        data.append(
            ProbationRow(
                employee=Ref(id=e.id, name=e.name), department=Ref(id=e.department_id, name=e.department.name),
                status=p.status, start_date=p.start_date, end_date=p.end_date, review_date=p.review_date,
                days_to_end=(p.end_date - today).days if p.end_date else None,
                ending_soon=bool(open_ and p.end_date and today <= p.end_date <= horizon),
                review_overdue=bool(open_ and p.review_date and p.review_date < today),
                end_overdue=bool(open_ and p.end_date and p.end_date < today),
            )
        )
    summary = ProbationSummary(
        total=len(data),
        ongoing=sum(1 for d in data if d.status == "ongoing"),
        confirmed=sum(1 for d in data if d.status == "confirmed"),
        extended=sum(1 for d in data if d.status == "extended"),
        ending_soon=sum(1 for d in data if d.ending_soon),
        review_overdue=sum(1 for d in data if d.review_overdue),
        end_overdue=sum(1 for d in data if d.end_overdue),
        window_days=window_days,
    )
    far = date.max
    keys = {
        "employeeName": lambda d: d.employee.name.lower(), "startDate": lambda d: d.start_date or far,
        "endDate": lambda d: d.end_date or far, "reviewDate": lambda d: d.review_date or far,
        "status": lambda d: d.status or "",
    }
    page, meta = _sort_and_page(data, params, keys, ["endDate", "employeeName"])
    return ProbationTracker(data=page, meta=meta, summary=summary)


