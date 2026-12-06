from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.schemas import TelemetryAck, TelemetryPing

router = APIRouter(prefix="/telemetry", tags=["telemetry"])


@router.post("", response_model=TelemetryAck, status_code=202)
async def ingest_ping(body: TelemetryPing, session: AsyncSession = Depends(get_session)):
    """Store an anonymous speed ping against the nearest road segment.

    Pings farther than the snap distance from any segment are acknowledged and dropped.
    """
    segment_id = (
        await session.execute(
            text(
                """
                WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS g),
                nearest AS (
                    SELECT s.segment_id FROM road_segments s, pt
                    WHERE ST_DWithin(s.geom::geography, pt.g::geography, :snap)
                    ORDER BY s.geom::geography <-> pt.g::geography
                    LIMIT 1
                )
                INSERT INTO user_telemetry (segment_id, recorded_speed_kmh)
                SELECT segment_id, :speed FROM nearest
                RETURNING segment_id
                """
            ),
            {
                "lng": body.lng,
                "lat": body.lat,
                "speed": body.speed_kmh,
                "snap": get_settings().snap_distance_m,
            },
        )
    ).scalar_one_or_none()
    await session.commit()
    return TelemetryAck(matched=segment_id is not None, segment_id=segment_id)
