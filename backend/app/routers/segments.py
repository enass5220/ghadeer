from fastapi import APIRouter, Depends, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.geo import rows_to_feature_collection
from app.schemas import FeatureCollection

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
