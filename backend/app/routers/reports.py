import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.geo import rows_to_feature_collection
from app.schemas import FeatureCollection, ReportCreate, ReportOut, ReportVote

router = APIRouter(prefix="/reports", tags=["reports"])

# A report is attached to the nearest road segment within this distance.
SNAP_DISTANCE_M = 30

REPORT_COLUMNS = """
    report_id, segment_id, severity_level, vehicle_clearance_min,
    confidence_score::float, source_type, confirmations_count, denials_count,
    is_active, created_at, last_confirmed_at
"""


@router.get("/active", response_model=FeatureCollection)
async def active_reports(
    lon: float | None = Query(None, ge=-180, le=180),
    lat: float | None = Query(None, ge=-90, le=90),
    radius_m: float = Query(5000, gt=0, le=50000),
    vehicle_clearance: int | None = Query(
        None, ge=1, le=3, description="Driver's vehicle class; hides hazards it can pass"
    ),
    session: AsyncSession = Depends(get_session),
) -> FeatureCollection:
    """Active hazards as GeoJSON, optionally within radius_m of (lon, lat).

    With vehicle_clearance, a hazard is kept only when the driver's vehicle class is
    below the minimum class that can pass it (vehicle_clearance_min), or when it is
    impassable. Without it (operators), every active hazard is returned.
    """
    params: dict = {}
    where = "is_active"
    if vehicle_clearance is not None:
        params["clearance"] = vehicle_clearance
        where += " AND (vehicle_clearance_min > :clearance OR severity_level = 3)"
    if lon is not None and lat is not None:
        params |= {"lon": lon, "lat": lat, "radius": radius_m}
        where += (
            " AND ST_DWithin(geom::geography,"
            " ST_SetSRID(ST_MakePoint(:lon, :lat), 4326)::geography, :radius)"
        )
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(geom)::json AS geometry, {REPORT_COLUMNS}
            FROM flood_reports WHERE {where}
            ORDER BY severity_level DESC, last_confirmed_at DESC
            """
        ),
        params,
    )
    return rows_to_feature_collection(rows.mappings())


@router.post("", response_model=ReportOut, status_code=201)
async def create_report(
    body: ReportCreate, session: AsyncSession = Depends(get_session)
) -> ReportOut:
    """Create a crowd report, snapped to the nearest segment within 30 m."""
    row = (
        (
            await session.execute(
                text(
                    f"""
                WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lon, :lat), 4326) AS g),
                nearest AS (
                    SELECT s.segment_id
                    FROM road_segments s, pt
                    WHERE ST_DWithin(s.geom::geography, pt.g::geography, :snap)
                    ORDER BY s.geom <-> pt.g
                    LIMIT 1
                )
                INSERT INTO flood_reports
                    (segment_id, geom, severity_level, vehicle_clearance_min, source_type)
                SELECT (SELECT segment_id FROM nearest), pt.g, :severity, :clearance,
                       'crowd_report'
                FROM pt
                RETURNING {REPORT_COLUMNS}
                """
                ),
                {
                    "lon": body.lon,
                    "lat": body.lat,
                    "snap": SNAP_DISTANCE_M,
                    "severity": body.severity_level,
                    "clearance": body.vehicle_clearance_min,
                },
            )
        )
        .mappings()
        .one()
    )
    await session.commit()
    return ReportOut(**row)


@router.post("/{report_id}/vote", response_model=ReportOut)
async def vote_report(
    report_id: uuid.UUID, body: ReportVote, session: AsyncSession = Depends(get_session)
) -> ReportOut:
    """Quick confirm / deny from a passing driver. Adjusts confidence and may retire it."""
    if body.confirm:
        sql = """
            UPDATE flood_reports SET
                confirmations_count = confirmations_count + 1,
                last_confirmed_at = NOW(),
                confidence_score = LEAST(100, confidence_score + 5)
            WHERE report_id = :id
        """
    else:
        sql = """
            UPDATE flood_reports SET
                denials_count = denials_count + 1,
                confidence_score = GREATEST(0, confidence_score - 10),
                is_active = is_active AND (denials_count + 1) < confirmations_count + 3
            WHERE report_id = :id
        """
    row = (
        (await session.execute(text(sql + f" RETURNING {REPORT_COLUMNS}"), {"id": report_id}))
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Report not found")
    await session.commit()
    return ReportOut(**row)
