"""Financial-year arithmetic for the holiday calendar.

A financial year (FY) runs 1 April - 31 March and is identified by its *start* year:
`2026` is FY 2026-27 = 2026-04-01 .. 2027-03-31.
"""

from datetime import date

FY_MIN, FY_MAX = 2000, 2100


def fy_range(financial_year: int) -> tuple[date, date]:
    return date(financial_year, 4, 1), date(financial_year + 1, 3, 31)


def fy_label(financial_year: int) -> str:
    return f"FY {financial_year}-{str(financial_year + 1)[-2:]}"


def shifted_dates(dates: list[date], years: int) -> list[date]:
    """Move every date by `years` whole years (negative = backwards), keeping month and day.

    Result order matches the input. 29 Feb is the only date that may not exist in the target
    year; it moves to **28 Feb** (a February holiday stays in February and inside the same FY).
    If another holiday already lands on 28 Feb, it moves to **1 Mar** instead, so a copy never
    produces two holidays on one day. Raises ValueError if 1 Mar is taken too (28 Feb, 29 Feb and
    1 Mar all being holidays); the caller turns that into a 422.
    """
    out: list[date | None] = [None] * len(dates)
    taken: set[date] = set()
    leap_days: list[int] = []
    for i, d in enumerate(dates):
        try:
            out[i] = d.replace(year=d.year + years)
        except ValueError:  # 29 Feb -> year without a 29 Feb
            leap_days.append(i)
            continue
        taken.add(out[i])
    for i in leap_days:
        year = dates[i].year + years
        for candidate in (date(year, 2, 28), date(year, 3, 1)):
            if candidate not in taken:
                out[i] = candidate
                taken.add(candidate)
                break
        else:
            raise ValueError(
                f"Cannot copy the holiday on {dates[i]}: 28 Feb and 1 Mar {year} are both taken"
            )
    return out  # type: ignore[return-value]
