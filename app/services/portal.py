"""Date helpers for the portal feeds (celebrations, upcoming holidays)."""

from datetime import UTC, date, datetime


def today() -> date:
    """UTC date; one function so tests can pin it."""
    return datetime.now(UTC).date()


def occurrence(d: date, year: int) -> date:
    """The day `d`'s month/day falls on in `year`. 29 Feb moves to 28 Feb in a non-leap year
    (same rule as the holiday-calendar copy)."""
    try:
        return d.replace(year=year)
    except ValueError:
        return date(year, 2, 28)


def next_occurrence_in(d: date, start: date, end: date) -> date | None:
    """The first date in [start, end] that is an anniversary of `d`, or None.

    A window can straddle New Year, so both years are tried.
    """
    for year in (start.year, end.year):
        candidate = occurrence(d, year)
        if start <= candidate <= end:
            return candidate
    return None
