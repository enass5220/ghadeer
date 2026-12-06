from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    postgis = (await session.execute(text("SELECT postgis_lib_version()"))).scalar_one()
    return {"status": "ok", "postgis": postgis}
