from datetime import date

import pytest

from app.services.portal import next_occurrence_in, occurrence


def err(r):
    return r.json()["error"]


# ---- date helpers ------------------------------------------------------------------------
def test_occurrence_moves_29_feb_to_28_feb_in_a_common_year():
    assert occurrence(date(2000, 2, 29), 2027) == date(2027, 2, 28)
    assert occurrence(date(2000, 2, 29), 2028) == date(2028, 2, 29)
    assert occurrence(date(1990, 12, 22), 2026) == date(2026, 12, 22)


def test_next_occurrence_handles_a_window_that_straddles_new_year():
    start, end = date(2026, 12, 20), date(2027, 1, 18)
    assert next_occurrence_in(date(1990, 1, 2), start, end) == date(2027, 1, 2)
    assert next_occurrence_in(date(1990, 12, 20), start, end) == date(2026, 12, 20)  # today counts
    assert next_occurrence_in(date(1990, 1, 19), start, end) is None
    assert next_occurrence_in(date(1990, 12, 19), start, end) is None


# ---- directory ---------------------------------------------------------------------------
async def test_directory_is_open_to_every_employee_and_work_contact_only(world, make):
    await make.employee(firstName="Grace", lastName="Hopper", title="Rear Admiral", phone="555-0100")
    r = await world.call(world.carol, "get", "/directory", params={"search": "grace hopper"})
    assert r.status_code == 200, r.text
    assert r.json()["meta"]["total"] == 1
    p = r.json()["data"][0]
    assert set(p) == {"id", "name", "firstName", "lastName", "title", "department", "team", "manager",
                      "email", "phone", "location", "workMode"}
    assert (p["name"], p["title"], p["phone"]) == ("Grace Hopper", "Rear Admiral", "555-0100")
    for secret in ("birthday", "address", "currentSalary", "status", "postalCode", "bloodGroup"):
        assert secret not in r.text, secret


async def test_directory_search_filter_sort_and_status(world, make):
    dep = await make.department("Sales")
    team = await make.team(dep["id"], "Field")
    boss = await make.employee(dep, team, firstName="Zed", lastName="Boss")
    await make.employee(dep, team, firstName="Amy", lastName="Adams", managerId=boss["id"], email="amy@corp.com")
    await make.employee(dep, team, firstName="Bea", lastName="Brown", status="probation")
    await make.employee(dep, team, firstName="Cal", lastName="Clark", status="onboarding")
    await make.employee(dep, team, firstName="Dan", lastName="Dunn", status="inactive")
    await make.employee(dep, team, firstName="Eli", lastName="Evans", status="offboarding")

    r = await world.call(world.bob, "get", "/directory", params={"departmentId": dep["id"]})
    names = [p["firstName"] for p in r.json()["data"]]
    assert names == ["Amy", "Bea", "Cal", "Zed"]  # sorted by first name; inactive and leaving people hidden
    amy = r.json()["data"][0]
    assert amy["manager"] == {"id": boss["id"], "name": "Zed Boss"} and amy["department"]["name"] == "Sales"
    r = await world.call(world.bob, "get", "/directory", params={"departmentId": dep["id"], "sort": "-lastName"})
    assert [p["lastName"] for p in r.json()["data"]] == ["Clark", "Brown", "Boss", "Adams"]
    for term, expected in (("amy@corp", 1), ("ADAMS", 1), ("amy adams", 1), ("nobody-here", 0)):
        r = await world.call(world.bob, "get", "/directory", params={"search": term})
        assert r.json()["meta"]["total"] == expected, term
    r = await world.call(world.bob, "get", "/directory", params={"departmentId": dep["id"], "pageSize": 2, "page": 2})
    assert [p["firstName"] for p in r.json()["data"]] == ["Cal", "Zed"]


# ---- celebrations ---------------------------------------------------------------------------
async def mk(make, **kw):
    # keep joinDate in the past but away from the window so only the dates under test appear
    return await make.employee(joinDate="2024-07-04", **kw)


def pin(monkeypatch, d: date):
    monkeypatch.setattr("app.api.v1.directory.today", lambda: d)


async def feed(world, who=None, **params):
    r = await world.call(who or world.bob, "get", "/celebrations", params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def test_celebrations_week_and_month_windows(world, make, monkeypatch):
    pin(monkeypatch, date(2026, 12, 20))
    soon = await mk(make, firstName="Soon", birthday="1990-12-22")
    today_b = await mk(make, firstName="Today", birthday="1985-12-20")
    edge = await mk(make, firstName="Edge", birthday="1991-12-26")        # last day of the week window
    later = await mk(make, firstName="Later", birthday="1992-12-27")      # day 8: month only
    wrap = await mk(make, firstName="Wrap", birthday="1993-01-02")        # next year
    far = await mk(make, firstName="Far", birthday="1994-01-19")          # just outside the month
    past = await mk(make, firstName="Past", birthday="1995-12-19")

    ids = lambda items: [c["employeeId"] for c in items if c["kind"] == "birthday"]  # noqa: E731
    week = await feed(world, range="week")
    assert ids(week) == [today_b["id"], soon["id"], edge["id"]]
    assert [c["date"] for c in week if c["kind"] == "birthday"] == ["2026-12-20", "2026-12-22", "2026-12-26"]
    month = await feed(world, range="month")
    assert ids(month) == [today_b["id"], soon["id"], edge["id"], later["id"], wrap["id"]]
    assert next(c for c in month if c["employeeId"] == wrap["id"])["date"] == "2027-01-02"
    assert not {far["id"], past["id"]} & set(ids(month))
    assert ids(await feed(world)) == ids(week)  # default is the week


async def test_birthdays_never_reveal_the_year_and_anniversaries_show_years(world, make, monkeypatch):
    pin(monkeypatch, date(2026, 12, 20))
    b = await mk(make, firstName="Birth", birthday="1990-12-22")
    a = await make.employee(firstName="Anni", joinDate="2019-12-21")
    fresh = await make.employee(firstName="Fresh", joinDate="2025-12-21")       # 1st anniversary
    new = await make.employee(firstName="Newbie", joinDate="2026-12-21")        # joined this year: nothing yet
    custom = await make.employee(firstName="Custom", joinDate="2010-03-01", workAnniversary="2016-12-23")
    items = await feed(world, range="week")
    by_emp = {(c["employeeId"], c["kind"]): c for c in items}
    birthday = by_emp[(b["id"], "birthday")]
    assert set(birthday) == {"employeeId", "name", "department", "kind", "date", "years"}
    assert birthday["date"] == "2026-12-22" and birthday["years"] is None
    assert "1990" not in str(items)  # the birth year is never in the feed
    assert by_emp[(a["id"], "anniversary")]["years"] == 7
    assert by_emp[(fresh["id"], "anniversary")]["years"] == 1
    assert (new["id"], "anniversary") not in by_emp
    assert by_emp[(custom["id"], "anniversary")]["years"] == 10  # the explicit anniversary date wins
    assert [c["date"] for c in items] == sorted(c["date"] for c in items)


async def test_celebrations_only_for_people_who_are_here(world, make, monkeypatch):
    pin(monkeypatch, date(2026, 12, 20))
    ids = []
    for status in ("active", "probation", "inactive", "offboarding", "onboarding"):
        e = await mk(make, firstName=status, birthday="1990-12-21", status=status)
        ids.append((status, e["id"]))
    got = {c["employeeId"] for c in await feed(world)}
    assert {i for s, i in ids if s in ("active", "probation")} <= got
    assert not {i for s, i in ids if s in ("inactive", "offboarding", "onboarding")} & got


async def test_leap_day_birthday_is_celebrated_on_28_feb_in_a_common_year(world, make, monkeypatch):
    pin(monkeypatch, date(2027, 2, 26))
    e = await mk(make, firstName="Leap", birthday="2000-02-29")
    c = next(c for c in await feed(world) if c["employeeId"] == e["id"] and c["kind"] == "birthday")
    assert c["date"] == "2027-02-28"


async def test_celebrations_range_is_validated_and_needs_login(world):
    r = await world.call(world.bob, "get", "/celebrations", params={"range": "year"})
    assert r.status_code == 422 and "range" in err(r)["fields"]
    # open to every logged-in employee without any permission
    assert (await world.call(world.carol, "get", "/celebrations")).status_code == 200


@pytest.mark.parametrize("path", ["/directory", "/celebrations"])
async def test_directory_feeds_are_not_available_without_a_session(path):
    import httpx

    from app.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test/api/v1") as c:
        assert (await c.get(path)).status_code == 401
