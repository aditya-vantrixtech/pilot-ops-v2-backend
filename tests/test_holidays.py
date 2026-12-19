from datetime import date

import pytest

from app.core.permissions import ALL_PERMISSIONS
from app.services.holidays import fy_range, shifted_dates

PW = "Passw0rd!x"
HR = ["holidays:create", "holidays:update", "holidays:delete"]


# ---- helpers ------------------------------------------------------------------------
def err(r):
    return r.json()["error"]


async def mk_calendar(client, fy=2026, quota=2, **kw):
    r = await client.post("/holiday-calendars", json={"financialYear": fy, "floatingQuota": quota, **kw})
    assert r.status_code == 201, r.text
    return r.json()


async def mk_holiday(client, cal_id, day, name="Holiday", type="fixed", **kw):
    r = await client.post(
        f"/holiday-calendars/{cal_id}/holidays", json={"name": name, "date": day, "type": type, **kw}
    )
    assert r.status_code == 201, r.text
    return r.json()


async def as_user(login, client, permissions, username="actor"):
    role = await client.post("/roles", json={"name": f"R-{username}", "permissions": permissions})
    assert role.status_code == 201, role.text
    r = await client.post("/users", json={
        "username": username, "name": "Test User", "roleId": role.json()["id"], "password": PW,
        "mustChangePassword": False,
    })
    assert r.status_code == 201, r.text
    return await login(username, PW)


# ---- pure date logic ----------------------------------------------------------------
def test_fy_range_runs_april_to_march():
    assert fy_range(2026) == (date(2026, 4, 1), date(2027, 3, 31))


def test_shifted_dates_plain_shift_keeps_order_and_month_day():
    src = [date(2023, 8, 15), date(2024, 1, 26), date(2024, 3, 25)]
    assert shifted_dates(src, 1) == [date(2024, 8, 15), date(2025, 1, 26), date(2025, 3, 25)]
    assert shifted_dates(src, -1) == [date(2022, 8, 15), date(2023, 1, 26), date(2023, 3, 25)]


def test_shifted_dates_leap_day_goes_to_28_feb():
    leap = date(2024, 2, 29)
    assert shifted_dates([leap], 1) == [date(2025, 2, 28)]
    assert shifted_dates([leap], -1) == [date(2023, 2, 28)]
    assert shifted_dates([leap], 4) == [date(2028, 2, 29)]  # target is a leap year: unchanged


def test_shifted_dates_leap_day_falls_back_to_1_mar_when_28_feb_is_taken():
    got = shifted_dates([date(2024, 2, 28), date(2024, 2, 29)], 1)
    assert got == [date(2025, 2, 28), date(2025, 3, 1)]
    # the fallback is decided after every other date is placed, so a real 1 Mar is not clobbered
    got = shifted_dates([date(2024, 2, 29), date(2024, 3, 1)], 1)
    assert got == [date(2025, 2, 28), date(2025, 3, 1)]


def test_shifted_dates_never_returns_duplicates_it_raises_instead():
    # 28 Feb, 29 Feb and 1 Mar are all holidays: 29 Feb has nowhere to go in a non-leap year
    with pytest.raises(ValueError):
        shifted_dates([date(2024, 2, 28), date(2024, 2, 29), date(2024, 3, 1)], 1)


# ---- calendars ----------------------------------------------------------------------
async def test_create_calendar_defaults_and_shape(client):
    r = await client.post("/holiday-calendars", json={"financialYear": 2026})
    assert r.status_code == 201, r.text
    cal = r.json()
    assert set(cal) == {"id", "createdAt", "updatedAt", "financialYear", "status", "floatingQuota", "holidays"}
    assert (cal["financialYear"], cal["status"], cal["floatingQuota"], cal["holidays"]) == (2026, "draft", 2, [])
    assert cal["id"].startswith("hcal_")


async def test_calendar_financial_year_unique(client):
    await mk_calendar(client, 2026)
    r = await client.post("/holiday-calendars", json={"financialYear": 2026, "floatingQuota": 2})
    assert r.status_code == 422 and "financialYear" in err(r)["fields"]


@pytest.mark.parametrize("quota", [-1, 31, 1.5, "2"])
async def test_floating_quota_is_an_int_between_0_and_30(client, quota):
    r = await client.post("/holiday-calendars", json={"financialYear": 2026, "floatingQuota": quota})
    assert r.status_code == 422 and "floatingQuota" in err(r)["fields"]
    cal = await mk_calendar(client, 2027)
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"floatingQuota": quota})
    assert r.status_code == 422 and "floatingQuota" in err(r)["fields"]


async def test_quota_may_exceed_number_of_floating_holidays(client):
    cal = await mk_calendar(client, 2026, quota=30)
    await mk_holiday(client, cal["id"], "2026-08-15")
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "published"})
    assert r.status_code == 200, r.text  # 30 floating allowed, 0 floating holidays defined


async def test_patch_calendar_partial_and_financial_year_immutable(client):
    cal = await mk_calendar(client, 2026, quota=2)
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"floatingQuota": 5, "financialYear": 2030})
    assert r.status_code == 200, r.text
    assert r.json()["floatingQuota"] == 5 and r.json()["financialYear"] == 2026
    assert r.json()["status"] == "draft"
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"floatingQuota": None})
    assert r.status_code == 422 and "floatingQuota" in err(r)["fields"]
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "archived"})
    assert r.status_code == 422 and "status" in err(r)["fields"]


async def test_publish_requires_at_least_one_holiday(client):
    cal = await mk_calendar(client, 2026)
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "published"})
    assert r.status_code == 422 and err(r)["code"] == "validation_error"
    assert "status" in err(r)["fields"]
    assert (await client.get("/holiday-calendars")).json()["data"][0]["status"] == "draft"

    await mk_holiday(client, cal["id"], "2026-10-02", "Gandhi Jayanti")
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "published"})
    assert r.status_code == 200 and r.json()["status"] == "published"
    # unpublish is allowed, and so is editing/deleting holidays while published
    h = r.json()["holidays"][0]
    assert (await client.patch(f"/holidays/{h['id']}", json={"name": "Renamed"})).status_code == 200
    assert (await client.delete(f"/holidays/{h['id']}")).status_code == 204
    r = await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "draft"})
    assert r.status_code == 200 and r.json()["status"] == "draft"


async def test_delete_published_calendar_is_refused_draft_deletes_its_holidays(client):
    cal = await mk_calendar(client, 2026)
    h = await mk_holiday(client, cal["id"], "2026-10-02")
    assert (await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "published"})).status_code == 200

    r = await client.delete(f"/holiday-calendars/{cal['id']}")
    assert r.status_code == 409 and err(r)["code"] == "calendar_published"
    assert "published" in err(r)["message"]
    assert (await client.get("/holiday-calendars")).json()["meta"]["total"] == 1

    await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "draft"})
    assert (await client.delete(f"/holiday-calendars/{cal['id']}")).status_code == 204
    assert (await client.get("/holiday-calendars")).json()["meta"]["total"] == 0
    # holidays are gone with it
    assert (await client.patch(f"/holidays/{h['id']}", json={"name": "x"})).status_code == 404


async def test_missing_ids_are_not_found(client):
    for method, path, body in (
        ("patch", "/holiday-calendars/hcal_nope", {"floatingQuota": 1}),
        ("delete", "/holiday-calendars/hcal_nope", None),
        ("post", "/holiday-calendars/hcal_nope/holidays", {"name": "x", "date": "2026-05-01", "type": "fixed"}),
        ("patch", "/holidays/hol_nope", {"name": "x"}),
        ("delete", "/holidays/hol_nope", None),
    ):
        r = await getattr(client, method)(path, **({"json": body} if body else {}))
        assert r.status_code == 404 and err(r)["code"] == "not_found", (method, path)


# ---- holidays -----------------------------------------------------------------------
async def test_holiday_crud_and_shape(client):
    cal = await mk_calendar(client)
    r = await client.post(f"/holiday-calendars/{cal['id']}/holidays", json={
        "name": "  Diwali  ", "date": "2026-11-08", "type": "fixed", "description": "Festival of lights",
    })
    assert r.status_code == 201, r.text
    h = r.json()
    assert set(h) == {"id", "createdAt", "updatedAt", "calendarId", "name", "date", "type", "description"}
    assert (h["calendarId"], h["name"], h["date"], h["type"]) == (cal["id"], "Diwali", "2026-11-08", "fixed")

    r = await client.patch(f"/holidays/{h['id']}", json={"type": "floating", "description": None})
    assert r.status_code == 200 and r.json()["type"] == "floating" and r.json()["description"] is None
    assert r.json()["name"] == "Diwali" and r.json()["date"] == "2026-11-08"
    assert (await client.delete(f"/holidays/{h['id']}")).status_code == 204
    assert (await client.delete(f"/holidays/{h['id']}")).status_code == 404


async def test_holiday_field_validation(client):
    cal = await mk_calendar(client)
    url = f"/holiday-calendars/{cal['id']}/holidays"
    ok = {"name": "X", "date": "2026-05-01", "type": "fixed"}
    for bad, field in (
        ({"name": "   "}, "name"),
        ({"name": "x" * 201}, "name"),
        ({"date": "05/01/2026"}, "date"),
        ({"date": "2026-05-01T00:00:00"}, "date"),
        ({"date": 1780000000}, "date"),
        ({"type": "optional"}, "type"),
        ({"description": "d" * 501}, "description"),
    ):
        r = await client.post(url, json={**ok, **bad})
        assert r.status_code == 422 and field in err(r)["fields"], (bad, r.text)
    r = await client.post(url, json={})
    assert {"name", "date", "type"} <= set(err(r)["fields"])


async def test_holiday_date_must_fall_inside_the_financial_year(client):
    cal = await mk_calendar(client, 2026)  # 2026-04-01 .. 2027-03-31
    for day in ("2026-03-31", "2027-04-01", "2026-01-26", "2025-12-25"):
        r = await client.post(f"/holiday-calendars/{cal['id']}/holidays",
                              json={"name": "X", "date": day, "type": "fixed"})
        assert r.status_code == 422 and "date" in err(r)["fields"], day
    assert "FY 2026-27" in err(r)["fields"]["date"]
    # both boundary days are inside, as is a date in the second calendar year
    for day in ("2026-04-01", "2027-03-31", "2027-01-26"):
        await mk_holiday(client, cal["id"], day)

    # PATCH enforces it too
    h = await mk_holiday(client, cal["id"], "2026-08-15")
    r = await client.patch(f"/holidays/{h['id']}", json={"date": "2027-04-01"})
    assert r.status_code == 422 and "date" in err(r)["fields"]
    assert (await client.patch(f"/holidays/{h['id']}", json={"date": "2027-02-01"})).status_code == 200


async def test_no_two_holidays_on_the_same_date_in_a_calendar(client):
    cal = await mk_calendar(client, 2026)
    other = await mk_calendar(client, 2027)
    a = await mk_holiday(client, cal["id"], "2026-08-15")
    r = await client.post(f"/holiday-calendars/{cal['id']}/holidays",
                          json={"name": "Dup", "date": "2026-08-15", "type": "floating"})
    assert r.status_code == 422 and "date" in err(r)["fields"]
    b = await mk_holiday(client, cal["id"], "2026-08-16")
    r = await client.patch(f"/holidays/{b['id']}", json={"date": "2026-08-15"})
    assert r.status_code == 422 and "date" in err(r)["fields"]
    # re-sending its own date is fine, and other calendars are independent
    assert (await client.patch(f"/holidays/{a['id']}", json={"date": "2026-08-15", "name": "same"})).status_code == 200
    await mk_holiday(client, other["id"], "2027-08-15")


async def test_list_embeds_holidays_sorted_and_defaults_to_newest_fy_first(client):
    c25, c26, c27 = [await mk_calendar(client, fy) for fy in (2025, 2026, 2027)]
    await mk_holiday(client, c26["id"], "2027-01-26", "Republic Day")
    await mk_holiday(client, c26["id"], "2026-08-15", "Independence Day")
    await mk_holiday(client, c26["id"], "2026-10-02", "Gandhi Jayanti")

    r = await client.get("/holiday-calendars")
    assert r.status_code == 200
    body = r.json()
    assert body["meta"] == {"page": 1, "pageSize": 20, "total": 3}
    assert [c["financialYear"] for c in body["data"]] == [2027, 2026, 2025]
    cal26 = next(c for c in body["data"] if c["financialYear"] == 2026)
    assert [h["date"] for h in cal26["holidays"]] == ["2026-08-15", "2026-10-02", "2027-01-26"]

    r = await client.get("/holiday-calendars", params={"sort": "financialYear", "pageSize": 2})
    assert [c["financialYear"] for c in r.json()["data"]] == [2025, 2026]
    assert r.json()["meta"]["total"] == 3
    r = await client.get("/holiday-calendars", params={"pageSize": 200})
    assert r.status_code == 200
    assert (await client.get("/holiday-calendars", params={"pageSize": 201})).status_code == 422
    assert {c25["id"], c27["id"]} <= {c["id"] for c in (await client.get("/holiday-calendars")).json()["data"]}


# ---- copy from previous year ---------------------------------------------------------
async def test_copy_from_previous_year_shifts_dates_and_leap_day(client):
    src = await mk_calendar(client, 2023)  # 2023-04-01 .. 2024-03-31, contains 29 Feb 2024
    await mk_holiday(client, src["id"], "2023-08-15", "Independence Day", "fixed", description="National")
    await mk_holiday(client, src["id"], "2023-11-12", "Diwali", "floating")
    await mk_holiday(client, src["id"], "2024-02-29", "Leap Day Off", "floating")
    await mk_holiday(client, src["id"], "2024-03-25", "Holi", "fixed")
    await client.patch(f"/holiday-calendars/{src['id']}", json={"status": "published"})

    r = await client.post("/holiday-calendars", json={
        "financialYear": 2024, "floatingQuota": 3, "copyFromFinancialYear": 2023,
    })
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["status"] == "draft" and new["floatingQuota"] == 3 and new["id"] != src["id"]
    got = [(h["date"], h["name"], h["type"], h["description"]) for h in new["holidays"]]
    assert got == [
        ("2024-08-15", "Independence Day", "fixed", "National"),
        ("2024-11-12", "Diwali", "floating", None),
        ("2025-02-28", "Leap Day Off", "floating", None),  # 29 Feb 2025 does not exist -> 28 Feb
        ("2025-03-25", "Holi", "fixed", None),
    ]
    assert all(h["calendarId"] == new["id"] for h in new["holidays"])
    assert {h["id"] for h in new["holidays"]}.isdisjoint({h["id"] for h in (await client.get("/holiday-calendars")).json()["data"][-1]["holidays"]})

    # the source is untouched
    srcs = next(c for c in (await client.get("/holiday-calendars")).json()["data"] if c["financialYear"] == 2023)
    assert srcs["status"] == "published" and len(srcs["holidays"]) == 4

    # a 4-year jump lands on another leap year: 29 Feb is kept
    r = await client.post("/holiday-calendars", json={"financialYear": 2027, "copyFromFinancialYear": 2023})
    assert r.status_code == 201, r.text
    assert "2028-02-29" in [h["date"] for h in r.json()["holidays"]]
    assert r.json()["floatingQuota"] == 2


async def test_copy_from_missing_calendar_is_a_validation_error_and_creates_nothing(client):
    r = await client.post("/holiday-calendars", json={"financialYear": 2026, "copyFromFinancialYear": 2025})
    assert r.status_code == 422 and "copyFromFinancialYear" in err(r)["fields"]
    assert (await client.get("/holiday-calendars")).json()["meta"]["total"] == 0
    r = await client.post("/holiday-calendars", json={"financialYear": 2026, "copyFromFinancialYear": None})
    assert r.status_code == 201  # null == no copy


# ---- permissions ----------------------------------------------------------------------
def test_holiday_permissions_are_in_the_catalog():
    assert {"holidays:create", "holidays:update", "holidays:delete"} <= set(ALL_PERMISSIONS)
    assert "holidays:view" not in ALL_PERMISSIONS


async def test_permission_catalog_lists_holidays_for_the_roles_screen(client):
    groups = {g["module"]: g for g in (await client.get("/permissions")).json()}
    assert [p["key"] for p in groups["holidays"]["permissions"]] == HR
    r = await client.post("/roles", json={"name": "HR", "permissions": HR})
    assert r.status_code == 201 and r.json()["permissions"] == HR


async def test_writes_require_their_permission_reads_need_only_login(client, anon, login):
    cal = await mk_calendar(client, 2026)
    h = await mk_holiday(client, cal["id"], "2026-08-15")
    await client.patch(f"/holiday-calendars/{cal['id']}", json={"status": "published"})

    assert (await anon.get("/holiday-calendars")).status_code == 401

    nobody = await as_user(login, client, ["employees:view"], "nobody")
    assert (await anon.get("/holiday-calendars", headers=nobody)).status_code == 200
    calls = [
        ("post", "/holiday-calendars", {"financialYear": 2030}, "holidays:create"),
        ("post", f"/holiday-calendars/{cal['id']}/holidays",
         {"name": "x", "date": "2026-09-01", "type": "fixed"}, "holidays:create"),
        ("patch", f"/holiday-calendars/{cal['id']}", {"floatingQuota": 1}, "holidays:update"),
        ("patch", f"/holidays/{h['id']}", {"name": "x"}, "holidays:update"),
        ("delete", f"/holidays/{h['id']}", None, "holidays:delete"),
        ("delete", f"/holiday-calendars/{cal['id']}", None, "holidays:delete"),
    ]
    for method, path, body, needed in calls:
        kw = {"json": body} if body is not None else {}
        r = await getattr(anon, method)(path, headers=nobody, **kw)
        assert r.status_code == 403 and needed in err(r)["message"], (method, path, r.text)

    # each permission unlocks exactly its own routes
    for needed in HR:
        who = await as_user(login, client, [needed], needed.split(":")[1] + "er")
        for method, path, body, perm in calls:
            kw = {"json": body} if body is not None else {}
            r = await getattr(anon, method)(path, headers=who, **kw)
            assert (r.status_code != 403) == (perm == needed), (needed, method, path, r.status_code)


async def test_drafts_are_only_listed_for_holidays_update(client, anon, login):
    pub = await mk_calendar(client, 2025)
    await mk_holiday(client, pub["id"], "2025-08-15")
    await client.patch(f"/holiday-calendars/{pub['id']}", json={"status": "published"})
    await mk_calendar(client, 2026)  # stays draft

    plain = await as_user(login, client, ["employees:view"], "emp")
    r = await anon.get("/holiday-calendars", headers=plain)
    assert [c["financialYear"] for c in r.json()["data"]] == [2025]
    assert r.json()["meta"]["total"] == 1  # total counts only what the caller may see

    editor = await as_user(login, client, ["holidays:update"], "editor")
    r = await anon.get("/holiday-calendars", headers=editor)
    assert [c["financialYear"] for c in r.json()["data"]] == [2026, 2025]
    assert [c["financialYear"] for c in (await client.get("/holiday-calendars")).json()["data"]] == [2026, 2025]
