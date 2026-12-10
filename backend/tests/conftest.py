"""Test setup.

Integration tests need a migrated + seeded PostGIS database. Point
TEST_DATABASE_URL (or DATABASE_URL) at it; they are skipped when it is unreachable.
Every test runs inside a transaction that is rolled back, so the seed data stays intact.
"""

import os

os.environ.setdefault("SCHEDULER_ENABLED", "false")
# Tests never call the public Nominatim service; street-name tests inject a fake one.
os.environ["NOMINATIM_ENABLED"] = "false"
os.environ["ADMIN_API_KEY"] = "test-admin-key"
# Tests choose their own model; never pick up one trained locally.
os.environ["MODEL_PATH"] = "/nonexistent/flood_xgb_latest.json"
if "TEST_DATABASE_URL" in os.environ:
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import get_session  # noqa: E402
from app.main import app  # noqa: E402

ADMIN_HEADERS = {"X-Admin-Key": "test-admin-key"}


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
async def db_session(db_engine):
    """A session whose commits become savepoints inside one rolled-back transaction."""
    async with db_engine.connect() as conn:
        trans = await conn.begin()
        session = AsyncSession(bind=conn, join_transaction_mode="create_savepoint")
        # Each test starts from "no weather yet", whatever the shared DB holds.
        await session.execute(text("DELETE FROM weather_observations"))
        yield session
        await session.close()
        await trans.rollback()


@pytest.fixture
async def client(db_session):
    async def override():
        yield db_session

    app.dependency_overrides[get_session] = override
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def set_weather(session: AsyncSession, precipitation: float, minutes_ago: int = 0) -> None:
    await session.execute(
        text(
            """
            INSERT INTO weather_observations (observed_at, latitude, longitude,
                precipitation_mm_h, rain_mm_h, soil_moisture_m3m3, is_raining)
            VALUES (NOW() - make_interval(mins => :ago), 32.3754, 15.0925, :p, :p, 0.35, :raining)
            """
        ),
        {"p": precipitation, "ago": minutes_ago, "raining": precipitation > 0},
    )
