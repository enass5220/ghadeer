from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.geo import rows_to_feature_collection
from app.queries import FORECAST_PARAMS, current_risk_sql
from app.schemas import FeatureCollection, SegmentFeedback, SegmentFeedbackOut
from services.weather import latest_observation

router = APIRouter(prefix="/segments", tags=["segments"])


@router.get("", response_model=FeatureCollection)
async def list_segments(
    bbox: str | None = Query(None, description="minLon,minLat,maxLon,maxLat"),
    min_probability: float = Query(0.0, ge=0, le=1),
    session: AsyncSession = Depends(get_session),
) -> FeatureCollection:
    """Road segments as GeoJSON, for the risk overlay layer."""
    params: dict = {"min_p": min_probability}
    where = "ai_flood_probability >= :min_p"
    if bbox:
        min_lon, min_lat, max_lon, max_lat = (float(v) for v in bbox.split(","))
        params |= {"x1": min_lon, "y1": min_lat, "x2": max_lon, "y2": max_lat}
        where += " AND geom && ST_MakeEnvelope(:x1, :y1, :x2, :y2, 4326)"
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(geom)::json AS geometry, segment_id, road_name,
                   min_elevation::float, max_elevation::float, baseline_speed_kmh::float,
                   basin_risk_score::float, ai_flood_probability::float,
                   forecast_flood_probability::float, forecast_peak_at,
                   known_flood_count, known_flood_at
            FROM road_segments WHERE {where}
            ORDER BY segment_id
            """
        ),
        params,
    )
    return rows_to_feature_collection(rows.mappings())


@router.post("/{segment_id}/feedback", response_model=SegmentFeedbackOut, status_code=201)
async def segment_feedback(
    segment_id: int, body: SegmentFeedback, session: AsyncSession = Depends(get_session)
) -> SegmentFeedbackOut:
    """A driver's answer on an AI-flagged road with no flood report: "dry" (no water now) or
    "deny" (a wrong alert). Stored with the AI's risk and the rain at the time; two drivers
    agreeing make a "not flooded" training label (migration 012). Anonymous."""
    weather = await latest_observation(session)
    fresh = weather is not None and not weather["is_stale"]
    raining = bool(fresh and weather["is_raining"])
    row = (
        (
            await session.execute(
                text(
                    f"""
                    INSERT INTO driver_ai_feedback (segment_id, action, predicted_risk,
                        precipitation_1h_mm, precipitation_24h_mm)
                    SELECT segment_id, :action, LEAST(1, ({current_risk_sql(raining)})), :p1, :p24
                    FROM road_segments WHERE segment_id = :id
                    RETURNING feedback_id, segment_id, action
                    """
                ),
                {
                    "id": segment_id,
                    "action": body.action,
                    "p1": weather["precipitation_mm_h"] if fresh else None,
                    "p24": weather["precipitation_24h_mm"] if fresh else None,
                    **FORECAST_PARAMS,
                },
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, detail="Segment not found")
    await session.commit()
    return SegmentFeedbackOut(**row)
