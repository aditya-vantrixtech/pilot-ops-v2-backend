async def test_me(client):
    r = await client.get("/me")
    assert r.status_code == 200
    assert set(r.json()) == {"id", "username", "name", "role", "permissions", "mustChangePassword", "employeeId"}


async def test_error_shape_404(client):
    r = await client.get("/employees/emp_nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


async def test_validation_error_shape(client):
    r = await client.post("/departments", json={})
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "validation_error"
    assert "name" in err["fields"]
