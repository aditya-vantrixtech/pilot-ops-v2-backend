import os

# Must be set before app modules read settings.
os.environ["DATABASE_URL"] = "postgresql+asyncpg://postgres:postgres@localhost:5433/pilot_ops_test"
os.environ["UPLOAD_DIR"] = "uploads_test"

import shutil  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

from app.core.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402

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


@pytest_asyncio.fixture
async def client(engine):
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override():
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = override
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as c:
        yield c
    app.dependency_overrides.clear()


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
