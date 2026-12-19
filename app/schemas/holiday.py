from datetime import date as Date
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.common import BaseOut, CamelModel, iso_date_only
from app.services.holidays import FY_MAX, FY_MIN

CalendarStatus = Literal["draft", "published"]
HolidayType = Literal["fixed", "floating"]


def _clean_name(v: str | None) -> str | None:
    if v is None:
        return v
    v = v.strip()
    if not v:
        raise ValueError("must not be blank")
    return v


def _clean_description(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    return v or None  # blank == no description


# ---- holidays -------------------------------------------------------------------
class HolidayIn(CamelModel):
    name: str = Field(max_length=200)
    date: Date
    type: HolidayType
    description: str | None = Field(None, max_length=500)

    _check_date = field_validator("date", mode="before")(iso_date_only)
    _check_name = field_validator("name")(_clean_name)
    _check_description = field_validator("description")(_clean_description)


class HolidayPatch(CamelModel):
    """Only fields that are sent change; name, date and type cannot be null."""

    name: str | None = Field(None, max_length=200)
    date: Date | None = None
    type: HolidayType | None = None
    description: str | None = Field(None, max_length=500)

    _check_date = field_validator("date", mode="before")(iso_date_only)
    _check_name = field_validator("name")(_clean_name)
    _check_description = field_validator("description")(_clean_description)


class HolidayOut(BaseOut):
    calendar_id: str
    name: str
    date: Date
    type: HolidayType
    description: str | None


# ---- calendars --------------------------------------------------------------------
class HolidayCalendarIn(CamelModel):
    # strict: "2", 2.0 and true are rejected instead of silently coerced
    financial_year: int = Field(strict=True, ge=FY_MIN, le=FY_MAX)
    floating_quota: int = Field(2, strict=True, ge=0, le=30)
    copy_from_financial_year: int | None = Field(None, strict=True, ge=FY_MIN, le=FY_MAX)


class HolidayCalendarPatch(CamelModel):
    """`financialYear` is immutable and therefore not accepted. Nulls are rejected."""

    floating_quota: int | None = Field(None, strict=True, ge=0, le=30)
    status: CalendarStatus | None = None


class HolidayCalendarOut(BaseOut):
    financial_year: int
    status: CalendarStatus
    floating_quota: int
    holidays: list[HolidayOut]
