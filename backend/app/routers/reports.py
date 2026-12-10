import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.schemas import ReportCreate, ReportOut, ReportVerify, StreetNameOut
from services.street_names import resolve_street_name

router = APIRouter(prefix="/reports", tags=["reports"])

INITIAL_CONFIDENCE = 75.0
CONFIRM_BOOST = 15.0
DENY_PENALTY = 25.0
DEACTIVATE_BELOW = 15.0

REPORT_COLUMNS = """
    report_id, segment_id, severity_level, vehicle_clearance_min,
    confidence_score::float, source_type, confirmations_count, denials_count,
    is_active, created_at, last_confirmed_at, road_name, road_name_source
"""


def clearance_for_severity(severity: int) -> int:
    """Minimum vehicle tier that can pass: severity 1 -> 1, 2 -> 2, 3 -> 3 (and above).

    The column is capped at 3; severity 3 hazards are shown to every tier regardless.
    """
    return severity


@router.get("/street-name", response_model=StreetNameOut)
async def street_name(
    lat: float = Query(ge=-90, le=90),
    lng: float = Query(ge=-180, le=180),
    session: AsyncSession = Depends(get_session),
) -> StreetNameOut:
    """The OpenStreetMap street name at a pin, shown while a driver places a report."""
    name, source = await resolve_street_name(session, lat, lng)
    return StreetNameOut(road_name=name, source=source)


@router.post("", response_model=ReportOut, status_code=201)
async def create_report(body: ReportCreate, session: AsyncSession = Depends(get_session)):
    """Drop a flood pin anywhere on the map (no distance limit from the driver).

    It links to the nearest road segment within the snap distance, or to body.segment_id
    (the AI-flagged road a driver confirms) when that is within it, and keeps the OSM
    street name at the pin (see services.street_names).
    """
    road_name, road_name_source = await resolve_street_name(session, body.lat, body.lng)
    row = (
        (
            await session.execute(
                text(
                    f"""
                WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS g),
                nearest AS (
                    SELECT s.segment_id
                    FROM road_segments s, pt
                    WHERE ST_DWithin(s.geom::geography, pt.g::geography, :snap)
                    ORDER BY (s.segment_id = :segment_id) IS TRUE DESC,
                             s.geom::geography <-> pt.g::geography
                    LIMIT 1
                )
                INSERT INTO flood_reports (segment_id, geom, severity_level,
                    vehicle_clearance_min, confidence_score, source_type,
                    road_name, road_name_source)
                SELECT (SELECT segment_id FROM nearest), pt.g, :severity, :clearance,
                       :confidence, 'crowd_report', :road_name, :road_name_source
                FROM pt
                RETURNING {REPORT_COLUMNS}
                """
                ),
                {
                    "lng": body.lng,
                    "lat": body.lat,
                    "snap": get_settings().snap_distance_m,
                    "segment_id": body.segment_id,
                    "severity": body.severity_level,
                    "clearance": clearance_for_severity(body.severity_level),
                    "confidence": INITIAL_CONFIDENCE,
                    "road_name": road_name,
                    "road_name_source": road_name_source,
                },
            )
        )
        .mappings()
        .one()
    )
    await session.commit()
    return ReportOut(**row)


@router.post("/{report_id}/verify", response_model=ReportOut)
async def verify_report(
    report_id: uuid.UUID, body: ReportVerify, session: AsyncSession = Depends(get_session)
):
    """Quick crowd confirmation from a passing driver.

    confirm: "still flooded": confidence + 15 (max 100), last_confirmed_at = now.
    dry:     "the water is gone": confidence - 25 (min 0); the spot leaves the map when it
             falls below 15. Time alone never retires a spot (it only fades to 20%), so
             drivers' "dry" votes, an operator, or Mawasim's "road reopened" are what take it
             off. A retired spot stays a known flood spot on its road (migration 010).
    deny:    "it was never flooded": as dry, and it counts as a denial (denials_count), which
             the ML pipeline reads as evidence the report was wrong. A dry vote does not:
             water that drained away still flooded the road.
    """
    if body.action == "confirm":
        sql = """
            UPDATE flood_reports SET
                confidence_score = LEAST(100, confidence_score + :boost),
                confirmations_count = confirmations_count + 1,
                last_confirmed_at = NOW(),
                confidence_updated_at = NOW()
            WHERE report_id = :id AND is_active
        """
    else:
        sql = """
            UPDATE flood_reports SET
                confidence_score = GREATEST(0, confidence_score - :penalty),
                denials_count = denials_count + CASE WHEN :deny THEN 1 ELSE 0 END,
                is_active = GREATEST(0, confidence_score - :penalty) >= :floor,
                confidence_updated_at = NOW()
            WHERE report_id = :id AND is_active
        """
    params = {
        "id": report_id,
        "boost": CONFIRM_BOOST,
        "penalty": DENY_PENALTY,
        "floor": DEACTIVATE_BELOW,
        "deny": body.action == "deny",
    }
    row = (
        (await session.execute(text(sql + f" RETURNING {REPORT_COLUMNS}"), params))
        .mappings()
        .one_or_none()
    )
    if row is None:
        exists = (
            await session.execute(
                text("SELECT 1 FROM flood_reports WHERE report_id = :id"), {"id": report_id}
            )
        ).scalar_one_or_none()
        raise HTTPException(
            status_code=409 if exists else 404,
            detail="Report is no longer active" if exists else "Report not found",
        )
    await session.commit()
    return ReportOut(**row)
