"""Test setup.

Integration tests need a migrated + seeded PostGIS database. Point
TEST_DATABASE_URL (or DATABASE_URL) at it; they are skipped when it is unreachable.
Every test runs inside a transaction that is rolled back, so the seed data stays intact.
"""

import os

os.environ.setdefault("SCHEDULER_ENABLED", "false")
if "TEST_DATABASE_URL" in os.environ:
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import get_session  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session")
async def db_engine():
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect():
            pass
    except Exception as exc:  # noqa: BLE001
        await engine.dispose()
        pytest.skip(f"PostGIS test database unreachable: {exc}")
    yield engine
    await engine.dispose()


@pytest.fixture
async def client(db_engine):
    async with db_engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint")

        async def override():
            yield session

        app.dependency_overrides[get_session] = override
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
        app.dependency_overrides.clear()
        await session.close()
        await trans.rollback()
