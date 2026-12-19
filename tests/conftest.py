import os

# Must be set before app modules read settings.
os.environ["DATABASE_URL"] = "postgresql+asyncpg://postgres:postgres@localhost:5433/pilot_ops_test"
os.environ["UPLOAD_DIR"] = "uploads_test"

import shutil  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.core.db import get_db  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.seed import seed_auth  # noqa: E402

TEST_URL = os.environ["DATABASE_URL"]


@pytest_asyncio.fixture(scope="session")
async def engine():
    eng = create_async_engine(TEST_URL, poolclass=NullPool)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await eng.dispose()
    shutil.rmtree("uploads_test", ignore_errors=True)


@pytest_asyncio.fixture(autouse=True)
async def clean_db(engine):
    yield
    names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest_asyncio.fixture(autouse=True)
async def seeded(engine, clean_db):
    """Seed Super Admin role + superadmin user for every test (what startup/migration does)."""
    from app.core.security import login_throttle

    login_throttle.reset()
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        await seed_auth(db)


def _http(engine, headers=None):
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = override
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://test/api/v1", headers=headers)


@pytest_asyncio.fixture
async def anon(engine, seeded):
    """Unauthenticated client."""
    async with _http(engine) as c:
        yield c
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def client(engine, seeded):
    """Client authenticated as the seeded Super Admin (password change already done)."""
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        user = (await db.execute(select(User).where(User.username == "superadmin"))).unique().scalar_one()
        user.must_change_password = False
        await db.commit()
        token, _ = create_access_token(user.id)
    async with _http(engine, {"Authorization": f"Bearer {token}"}) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def login(anon):
    """login(username, password) -> Authorization headers (asserts success)."""

    async def _login(username, password):
        r = await anon.post("/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['accessToken']}"}

    return _login


# ---- factories --------------------------------------------------------------
@pytest.fixture
def make(client):
    class Factory:
        async def department(self, name="Engineering", **kw):
            r = await client.post("/departments", json={"name": name, **kw})
            assert r.status_code == 201, r.text
            return r.json()

        async def team(self, department_id, name="Platform", **kw):
            r = await client.post("/teams", json={"name": name, "departmentId": department_id, **kw})
            assert r.status_code == 201, r.text
            return r.json()

        async def employee(self, dep=None, team=None, **kw):
            dep = dep or await self.department(f"Dept{os.urandom(3).hex()}")
            team = team or await self.team(dep["id"], f"Team{os.urandom(3).hex()}")
            n = os.urandom(3).hex()
            body = {
                "employeeCode": f"E-{n}",
                "firstName": "Ada",
                "lastName": f"L{n}",
                "email": f"ada.{n}@example.com",
                "title": "Engineer",
                "role": "Developer",
                "departmentId": dep["id"],
                "teamId": team["id"],
                "joinDate": "2024-01-15",
                **kw,
            }
            r = await client.post("/employees", json=body)
            assert r.status_code == 201, r.text
            return r.json()

    return Factory()


# ---- people with relationships (appraisal / goal tests) ----------------------------------
WORLD_PW = "Passw0rd!x"
_WORLD_GOAL = {"kind": "goal", "title": "Ship the thing"}


@pytest_asyncio.fixture
async def world(client, anon, login, make):
    dep = await make.department("Eng")
    team = await make.team(dep["id"], "Platform")

    async def person(username, perms=(), manager=None):
        kw = {"managerId": manager.emp["id"]} if manager else {}
        emp = await make.employee(dep, team, **kw)
        role = await client.post("/roles", json={"name": f"R-{username}", "permissions": list(perms)})
        assert role.status_code == 201, role.text
        r = await client.post("/users", json={
            "username": username, "name": username.title(), "roleId": role.json()["id"],
            "password": WORLD_PW, "employeeId": emp["id"], "mustChangePassword": False})
        assert r.status_code == 201, r.text
        return SimpleNamespace(emp=emp, id=emp["id"], h=await login(username, WORLD_PW))

    w = SimpleNamespace()
    w.alice = await person("alice")
    w.bob = await person("bob", manager=w.alice)
    w.carol = await person("carol")  # unrelated
    w.hr = await person("hrbp", ["appraisals:view", "appraisals:create", "appraisals:edit", "appraisals:delete"])
    w.viewer = await person("viewer", ["appraisals:view"])  # HR read-only
    w.client = anon

    async def call(who, method, path, **kw):
        return await getattr(anon, method)(path, headers=who.h, **kw)

    w.call = call

    async def goal(who, employee=None, **kw):
        body = {**_WORLD_GOAL, **kw}
        if employee is not None:
            body["employeeId"] = employee.id
        r = await call(who, "post", "/goals", json=body)
        assert r.status_code == 201, r.text
        return r.json()

    w.goal = goal
    w.admin = client
    return w


