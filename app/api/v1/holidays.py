from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import DB, CurrentUserDep, ListParams, paginate, require_permission
from app.api.helpers import apply_patch, commit_unique, field_error, get_or_404
from app.core.audit import audit
from app.core.errors import AppError
from app.models.holiday import Holiday, HolidayCalendar
from app.schemas.common import Page
from app.schemas.holiday import (
    HolidayCalendarIn,
    HolidayCalendarOut,
    HolidayCalendarPatch,
    HolidayIn,
    HolidayOut,
    HolidayPatch,
)
from app.services.holidays import fy_label, fy_range, shifted_dates

# Read (GET) is open to every authenticated user; each write route declares its own permission
# (the module-level `require_module` guard would map PATCH to `edit`, but this module uses `update`).
router = APIRouter(tags=["holidays"])

CAL = "Holiday calendar"
_SORT = {"financialYear", "status", "floatingQuota", "createdAt", "updatedAt"}
_DRAFT_VISIBILITY = "holidays:update"


@dataclass
class CalendarListParams(ListParams):
    sort: str = Query("-financialYear")


def _calendar_options() -> list:
    return [selectinload(HolidayCalendar.holidays)]


# ---- calendars ------------------------------------------------------------------
@router.get("/holiday-calendars", response_model=Page[HolidayCalendarOut])
async def list_holiday_calendars(
    db: DB, params: Annotated[CalendarListParams, Depends()], user: CurrentUserDep
):
    """All calendars with their holidays embedded. Drafts are only returned to `holidays:update`."""
    stmt = select(HolidayCalendar).options(*_calendar_options())
    if _DRAFT_VISIBILITY not in user.permissions:
        stmt = stmt.where(HolidayCalendar.status == "published")
    rows, meta = await paginate(db, stmt, HolidayCalendar, params, None, _SORT)
    return Page(data=[HolidayCalendarOut.model_validate(r) for r in rows], meta=meta)


@router.post("/holiday-calendars", response_model=HolidayCalendarOut, status_code=201)
async def create_holiday_calendar(
    body: HolidayCalendarIn, db: DB, actor=Depends(require_permission("holidays:create"))
):
    """Create a draft calendar (`holidays:create`). `financialYear` is the start year (2026 = FY 2026-27).

    With `copyFromFinancialYear`, that calendar's holidays are copied with every date moved by
    (financialYear - copyFromFinancialYear) years. 29 Feb moves to 28 Feb when the target year has no
    29 Feb (to 1 Mar if 28 Feb is already a holiday in the copy). Unknown source or taken year: 422.
    """
    fy = body.financial_year
    taken = f"A calendar for {fy_label(fy)} already exists"
    if (await db.execute(select(HolidayCalendar.id).where(HolidayCalendar.financial_year == fy))).first():
        raise field_error("financialYear", taken)

    source = None
    if body.copy_from_financial_year is not None:
        source = (
            await db.execute(
                select(HolidayCalendar)
                .where(HolidayCalendar.financial_year == body.copy_from_financial_year)
                .options(*_calendar_options())
            )
        ).scalar_one_or_none()
        if source is None:
            raise field_error(
                "copyFromFinancialYear",
                f"No calendar exists for {fy_label(body.copy_from_financial_year)}",
            )

    cal = HolidayCalendar(financial_year=fy, floating_quota=body.floating_quota, status="draft")
    db.add(cal)
    await db.flush()
    if source is not None:
        src = list(source.holidays)  # already sorted by date
        try:
            dates = shifted_dates([h.date for h in src], fy - source.financial_year)
        except ValueError as exc:
            raise field_error("copyFromFinancialYear", str(exc)) from exc
        db.add_all(
            Holiday(calendar_id=cal.id, name=h.name, date=d, type=h.type, description=h.description)
            for h, d in zip(src, dates, strict=True)
        )
    await commit_unique(db, "uq_holiday_calendars_financial_year", "financialYear", taken)
    audit("holiday_calendar_created", actor=actor.id, calendar=cal.id, fy=fy,
          copied_from=body.copy_from_financial_year)
    return await get_or_404(db, HolidayCalendar, cal.id, _calendar_options(), populate=True)


@router.patch("/holiday-calendars/{calendarId}", response_model=HolidayCalendarOut)
async def update_holiday_calendar(
    calendarId: str,
    body: HolidayCalendarPatch,
    db: DB,
    actor=Depends(require_permission("holidays:update")),
):
    """Change `floatingQuota` and/or `status` (`holidays:update`). `financialYear` cannot change.

    Publishing needs at least one holiday (422 on `status`). Unpublishing is allowed.
    """
    cal = await get_or_404(db, HolidayCalendar, calendarId, _calendar_options(), CAL)
    patch = body.model_dump(exclude_unset=True)
    if patch.get("status") == "published" and cal.status != "published" and not cal.holidays:
        raise field_error("status", "Add at least one holiday before publishing")
    apply_patch(cal, patch)  # rejects nulls
    await db.commit()
    audit("holiday_calendar_updated", actor=actor.id, calendar=calendarId, changed=",".join(patch))
    return await get_or_404(db, HolidayCalendar, calendarId, _calendar_options(), populate=True)


@router.delete("/holiday-calendars/{calendarId}", status_code=204)
async def delete_holiday_calendar(
    calendarId: str, db: DB, actor=Depends(require_permission("holidays:delete"))
):
    """Delete a draft calendar and its holidays (`holidays:delete`). A published one is refused: 409 `calendar_published`."""
    cal = await get_or_404(db, HolidayCalendar, calendarId, label=CAL)
    refuse = AppError(
        409, "A published calendar cannot be deleted; unpublish it first", code="calendar_published"
    )
    if cal.status == "published":
        raise refuse
    # Conditional delete so a publish that lands between the check and here still wins.
    # Holidays go with it (ON DELETE CASCADE).
    res = await db.execute(
        delete(HolidayCalendar).where(
            HolidayCalendar.id == calendarId, HolidayCalendar.status == "draft"
        )
    )
    if res.rowcount == 0:
        raise refuse
    await db.commit()
    audit("holiday_calendar_deleted", actor=actor.id, calendar=calendarId, fy=cal.financial_year)
    return Response(status_code=204)


# ---- holidays -------------------------------------------------------------------
async def _check_date(db: AsyncSession, cal: HolidayCalendar, day, exclude_id: str | None = None):
    start, end = fy_range(cal.financial_year)
    if not start <= day <= end:
        raise field_error(
            "date", f"Must fall within {fy_label(cal.financial_year)} ({start} to {end})"
        )
    stmt = select(Holiday.id).where(Holiday.calendar_id == cal.id, Holiday.date == day)
    if exclude_id:
        stmt = stmt.where(Holiday.id != exclude_id)
    if (await db.execute(stmt)).first():
        raise field_error("date", f"Another holiday in this calendar is already on {day}")


_DUP_DATE = "Another holiday in this calendar is already on that date"


@router.post(
    "/holiday-calendars/{calendarId}/holidays", response_model=HolidayOut, status_code=201
)
async def create_holiday(
    calendarId: str,
    body: HolidayIn,
    db: DB,
    actor=Depends(require_permission("holidays:create")),
):
    """Add a holiday (`holidays:create`). `date` must be inside the calendar's FY and unused (422 on `date`).

    Allowed in published calendars too.
    """
    cal = await get_or_404(db, HolidayCalendar, calendarId, label=CAL)
    await _check_date(db, cal, body.date)
    holiday = Holiday(calendar_id=cal.id, **body.model_dump())
    db.add(holiday)
    await commit_unique(db, "uq_holidays_calendar_date", "date", _DUP_DATE)
    audit("holiday_created", actor=actor.id, holiday=holiday.id, calendar=cal.id)
    return await get_or_404(db, Holiday, holiday.id, populate=True)


@router.patch("/holidays/{holidayId}", response_model=HolidayOut)
async def update_holiday(
    holidayId: str,
    body: HolidayPatch,
    db: DB,
    actor=Depends(require_permission("holidays:update")),
):
    """Partial update (`holidays:update`); a changed `date` gets the same checks as on create."""
    holiday = await get_or_404(db, Holiday, holidayId, label="Holiday")
    patch = body.model_dump(exclude_unset=True)
    if patch.get("date") is not None and patch["date"] != holiday.date:
        cal = await get_or_404(db, HolidayCalendar, holiday.calendar_id, label=CAL)
        await _check_date(db, cal, patch["date"], exclude_id=holiday.id)
    apply_patch(holiday, patch)  # rejects nulls
    await commit_unique(db, "uq_holidays_calendar_date", "date", _DUP_DATE)
    audit("holiday_updated", actor=actor.id, holiday=holidayId, changed=",".join(patch))
    return await get_or_404(db, Holiday, holidayId, populate=True)


@router.delete("/holidays/{holidayId}", status_code=204)
async def delete_holiday(
    holidayId: str, db: DB, actor=Depends(require_permission("holidays:delete"))
):
    holiday = await get_or_404(db, Holiday, holidayId, label="Holiday")
    await db.delete(holiday)
    await db.commit()
    audit("holiday_deleted", actor=actor.id, holiday=holidayId, calendar=holiday.calendar_id)
    return Response(status_code=204)
