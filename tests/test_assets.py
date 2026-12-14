import os
from datetime import date, timedelta


def _asset_body(**kw):
    n = os.urandom(3).hex()
    return {
        "name": "MacBook Pro",
        "serialNumber": f"SN-{n}",
        "category": "Laptop",
        "brand": "Apple",
        "model": "M3",
        "location": "HQ",
        "purchaseDate": "2024-01-10",
        "warrantyExpiry": "2027-01-10",
        **kw,
    }


async def _asset(client, **kw):
    r = await client.post("/assets", json=_asset_body(**kw))
    assert r.status_code == 201, r.text
    return r.json()


async def test_create_defaults_and_validation(client):
    a = await _asset(client)
    assert a["id"].startswith("ast_")
    assert a["status"] == "Available" and a["assignedTo"] is None and a["assignedToId"] is None

    r = await client.post("/assets", json=_asset_body(serialNumber=a["serialNumber"]))
    assert r.status_code == 409 and "serialNumber" in r.json()["error"]["fields"]

    r = await client.post("/assets", json=_asset_body(status="Assigned"))
    assert r.status_code == 422 and "assignedToId" in r.json()["error"]["fields"]
    r = await client.post("/assets", json=_asset_body(assignedToId="emp_missing"))
    assert r.status_code == 422 and "employeeId" in r.json()["error"]["fields"]
    r = await client.post("/assets", json=_asset_body(status="Broken"))
    assert r.status_code == 422


async def test_create_with_assignee_opens_assignment(client, make):
    emp = await make.employee()
    a = await _asset(client, assignedToId=emp["id"], status="Available")
    assert a["status"] == "Assigned"
    assert a["assignedTo"] == {"id": emp["id"], "name": f"{emp['firstName']} {emp['lastName']}"}
    h = (await client.get(f"/assets/{a['id']}/history")).json()
    assert h["meta"]["total"] == 1 and h["data"][0]["returnedAt"] is None
    assert h["data"][0]["assignedBy"] == {"id": "usr_superadmin", "name": "Super Admin"}


async def test_assign_unassign_history_lifecycle(client, make):
    e1, e2 = await make.employee(), await make.employee()
    a = await _asset(client)
    base = f"/assets/{a['id']}"

    r = await client.post(f"{base}/assign", json={"employeeId": e1["id"]})
    assert r.status_code == 200 and r.json()["status"] == "Assigned"
    # reassign closes the first assignment
    r = await client.post(f"{base}/assign", json={"employeeId": e2["id"]})
    assert r.json()["assignedToId"] == e2["id"]
    # assigning to the same person again is a no-op
    await client.post(f"{base}/assign", json={"employeeId": e2["id"]})

    r = await client.post(f"{base}/unassign")
    assert r.json()["status"] == "Available" and r.json()["assignedTo"] is None
    assert (await client.post(f"{base}/unassign")).status_code == 409

    hist = (await client.get(f"{base}/history")).json()
    assert hist["meta"]["total"] == 2
    newest, oldest = hist["data"]
    assert newest["employeeId"] == e2["id"] and newest["returnedAt"] is not None
    assert oldest["employeeId"] == e1["id"] and oldest["returnedAt"] is not None
    assert newest["assignedAt"] >= oldest["assignedAt"]
    assert newest["employee"]["id"] == e2["id"]


async def test_cannot_assign_retired_or_to_inactive_or_unknown(client, make):
    emp = await make.employee()
    gone = await make.employee()
    await client.delete(f"/employees/{gone['id']}")
    a = await _asset(client, status="Retired")
    assert (await client.post(f"/assets/{a['id']}/assign", json={"employeeId": emp["id"]})).status_code == 409
    b = await _asset(client)
    assert (await client.post(f"/assets/{b['id']}/assign", json={"employeeId": gone["id"]})).status_code == 422
    assert (await client.post(f"/assets/{b['id']}/assign", json={"employeeId": "emp_x"})).status_code == 422
    assert (await client.post("/assets/ast_missing/assign", json={"employeeId": emp["id"]})).status_code == 404


async def test_patch_keeps_status_and_assignee_consistent(client, make):
    emp = await make.employee()
    a = await _asset(client)
    url = f"/assets/{a['id']}"

    r = await client.patch(url, json={"status": "Assigned"})
    assert r.status_code == 422
    r = await client.patch(url, json={"assignedToId": emp["id"]})
    assert r.json()["status"] == "Assigned" and r.json()["assignedTo"]["id"] == emp["id"]
    r = await client.patch(url, json={"assignedToId": emp["id"], "status": "Retired"})
    assert r.status_code == 422
    # moving to In Repair returns the asset
    r = await client.patch(url, json={"status": "In Repair"})
    assert r.json()["status"] == "In Repair" and r.json()["assignedTo"] is None
    hist = (await client.get(f"{url}/history")).json()["data"]
    assert hist[0]["returnedAt"] is not None
    # explicit null unassigns
    await client.patch(url, json={"assignedToId": emp["id"]})  # In Repair -> assign via patch
    r = await client.patch(url, json={"assignedToId": None})
    assert r.json()["status"] == "Available" and r.json()["assignedToId"] is None
    # plain field edit
    assert (await client.patch(url, json={"location": "Remote"})).json()["location"] == "Remote"
    assert (await client.patch(url, json={"name": None})).status_code == 422


async def test_delete_rules(client, make):
    emp = await make.employee()
    a = await _asset(client, assignedToId=emp["id"])
    assert (await client.delete(f"/assets/{a['id']}")).status_code == 409
    await client.post(f"/assets/{a['id']}/unassign")
    assert (await client.delete(f"/assets/{a['id']}")).status_code == 204
    assert (await client.get(f"/assets/{a['id']}")).status_code == 404
    assert (await client.get(f"/assets/{a['id']}/history")).status_code == 404


async def test_list_filters_search_sort(client, make):
    emp = await make.employee()
    await _asset(client, name="Dell XPS", category="Laptop", brand="Dell", assignedToId=emp["id"])
    await _asset(client, name="iPhone 15", category="Phone", brand="Apple")
    await _asset(client, name="Old Monitor", category="Monitor", brand="LG", status="Retired")

    r = await client.get("/assets", params={"category": "Laptop"})
    assert [x["name"] for x in r.json()["data"]] == ["Dell XPS"]
    assert r.json()["meta"]["total"] == 1
    assert (await client.get("/assets", params={"status": "Retired"})).json()["meta"]["total"] == 1
    r = await client.get("/assets", params={"assignedToId": emp["id"]})
    assert [x["name"] for x in r.json()["data"]] == ["Dell XPS"]
    r = await client.get("/assets", params={"search": "apple"})
    assert [x["name"] for x in r.json()["data"]] == ["iPhone 15"]
    r = await client.get("/assets", params={"sort": "name", "pageSize": 2})
    assert [x["name"] for x in r.json()["data"]] == ["Dell XPS", "iPhone 15"]
    assert r.json()["meta"]["total"] == 3


async def test_expiring_window_order_limit(client):
    t = date.today()
    d = lambda n: (t + timedelta(days=n)).isoformat()  # noqa: E731
    soon = await _asset(client, name="soon", warrantyExpiry=d(10))
    later = await _asset(client, name="later", warrantyExpiry=d(200))
    await _asset(client, name="far", warrantyExpiry=d(900))
    await _asset(client, name="expired", warrantyExpiry=d(-5))
    await _asset(client, name="retired", warrantyExpiry=d(20), status="Retired")
    today_ = await _asset(client, name="today", warrantyExpiry=d(0))

    r = await client.get("/assets/expiring", params={"days": 365, "limit": 5})
    assert r.status_code == 200
    assert [x["id"] for x in r.json()["data"]] == [today_["id"], soon["id"], later["id"]]
    assert r.json()["meta"]["total"] == 3

    r = await client.get("/assets/expiring", params={"days": 365, "limit": 2})
    assert len(r.json()["data"]) == 2 and r.json()["meta"]["total"] == 3
    assert (await client.get("/assets/expiring", params={"days": 0})).status_code == 422
