from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

engine = create_async_engine(get_settings().database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    """One session per request.

    Routes commit explicitly (`await db.commit()`) *before* returning, so the data is durable
    before the client sees the response. Uncommitted work is rolled back when the session closes.
    """
    async with SessionLocal() as session:
        yield session
