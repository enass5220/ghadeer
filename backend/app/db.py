from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.dburl import to_sqlalchemy_asyncpg

# Small pool: free-tier poolers (Supabase session mode, Neon) allow few connections.
engine = create_async_engine(
    to_sqlalchemy_asyncpg(get_settings().database_url),
    pool_pre_ping=True,
    pool_size=3,
    max_overflow=2,
    pool_recycle=1800,
)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session
