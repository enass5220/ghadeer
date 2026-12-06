"""GeoJSON queries shared by the public hazard feed and the admin overview."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.geo import rows_to_feature_collection
from app.schemas import FeatureCollection

# Segment-level hazards shown while it rains
BASIN_RISK_HAZARD_ABOVE = 75.0
AI_PROBABILITY_HAZARD_FROM = 0.70
# A high-probability segment leaves the "needs verification" queue for this long after a
# field check.
VERIFY_COOLDOWN_HOURS = 6

# Machine-generated reports that no driver or operator has confirmed yet.
UNCONFIRMED_MACHINE_REPORT = (
    "source_type IN ('traffic_anomaly', 'ai_prediction') AND confirmations_count = 0"
)


async def report_features(
    session: AsyncSession, where: str = "TRUE", params: dict[str, Any] | None = None
) -> FeatureCollection:
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(geom)::json AS geometry, 'report' AS hazard_type,
                   report_id::text AS report_id, segment_id, severity_level,
                   vehicle_clearance_min, confidence_score::float, source_type,
                   confirmations_count, denials_count, created_at, last_confirmed_at
            FROM flood_reports
            WHERE is_active AND ({where})
            ORDER BY severity_level DESC, confidence_score DESC
            """
        ),
        params or {},
    )
    return rows_to_feature_collection(rows.mappings())


async def segment_features(
    session: AsyncSession, where: str, params: dict[str, Any] | None = None
) -> FeatureCollection:
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(geom)::json AS geometry, 'segment_risk' AS hazard_type,
                   segment_id, road_name, basin_risk_score::float,
                   ai_flood_probability::float, min_elevation::float, max_elevation::float,
                   CASE WHEN basin_risk_score > :basin_cut THEN 'basin' ELSE 'ai' END
                       AS risk_reason,
                   (SELECT MAX(v.verified_at) FROM ai_field_verifications v
                    WHERE v.segment_id = road_segments.segment_id) AS last_verified_at
            FROM road_segments
            WHERE {where}
            ORDER BY ai_flood_probability DESC, basin_risk_score DESC
            """
        ),
        {"basin_cut": BASIN_RISK_HAZARD_ABOVE, **(params or {})},
    )
    return rows_to_feature_collection(rows.mappings())


async def risky_segment_features(session: AsyncSession) -> FeatureCollection:
    return await segment_features(
        session,
        "basin_risk_score > :basin_cut OR ai_flood_probability >= :ai_cut",
        {"ai_cut": AI_PROBABILITY_HAZARD_FROM},
    )


async def segments_needing_verification(session: AsyncSession) -> FeatureCollection:
    """High-probability AI segments with no field check in the last VERIFY_COOLDOWN_HOURS."""
    return await segment_features(
        session,
        """ai_flood_probability >= :ai_cut AND NOT EXISTS (
               SELECT 1 FROM ai_field_verifications v
               WHERE v.segment_id = road_segments.segment_id
                 AND v.verified_at > NOW() - make_interval(hours => :cooldown))""",
        {"ai_cut": AI_PROBABILITY_HAZARD_FROM, "cooldown": VERIFY_COOLDOWN_HOURS},
    )
