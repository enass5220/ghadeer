"""GeoJSON queries shared by the public hazard feed and the admin overview."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.geo import rows_to_feature_collection
from app.schemas import FeatureCollection

# Segment-level hazards shown while it rains
BASIN_RISK_HAZARD_ABOVE = 75.0
AI_PROBABILITY_HAZARD_FROM = 0.70
# Forecast risk: drivers see a road as "possible flooding" from this forecast probability,
# from now until FORECAST_GRACE_HOURS after its worst forecast hour.
FORECAST_HAZARD_FROM = 0.70
FORECAST_GRACE_HOURS = 2
# The operator's field-check list: roads from this risk (now or forecast), worst first.
FIELD_CHECK_FROM = 0.15
FIELD_CHECK_LIMIT = 30
# A flood spot nobody has confirmed for this long comes back for a "still flooded?" check:
# spots stay on the map until someone says the water is gone.
RECHECK_AFTER_HOURS = 12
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
                   confirmations_count, denials_count, created_at, last_confirmed_at,
                   GREATEST(last_confirmed_at, field_verified_at) AS last_seen_at,
                   external_place, external_url, road_name
            FROM flood_reports
            WHERE is_active AND ({where})
            ORDER BY severity_level DESC, confidence_score DESC
            """
        ),
        params or {},
    )
    return rows_to_feature_collection(rows.mappings())


async def segment_features(
    session: AsyncSession,
    where: str,
    params: dict[str, Any] | None = None,
    order: str = "ai_flood_probability DESC, basin_risk_score DESC",
) -> FeatureCollection:
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(geom)::json AS geometry, 'segment_risk' AS hazard_type,
                   segment_id, road_name, basin_risk_score::float,
                   ai_flood_probability::float, min_elevation::float, max_elevation::float,
                   forecast_flood_probability::float, forecast_peak_at,
                   known_flood_count, known_flood_at,
                   CASE WHEN basin_risk_score > :basin_cut THEN 'basin'
                        WHEN known_flood_count > 0 THEN 'known_flood'
                        WHEN ai_flood_probability >= :ai_cut THEN 'ai'
                        ELSE 'forecast' END AS risk_reason,
                   (SELECT MAX(v.verified_at) FROM ai_field_verifications v
                    WHERE v.segment_id = road_segments.segment_id) AS last_verified_at
            FROM road_segments
            WHERE {where}
            ORDER BY {order}
            """
        ),
        {
            "basin_cut": BASIN_RISK_HAZARD_ABOVE,
            "ai_cut": AI_PROBABILITY_HAZARD_FROM,
            **(params or {}),
        },
    )
    return rows_to_feature_collection(rows.mappings())


# A forecast score still applies: its worst hour is ahead, or only just passed.
FORECAST_VALID = "forecast_peak_at > NOW() - make_interval(hours => :fc_grace)"
FORECAST_PARAMS = {"fc_grace": FORECAST_GRACE_HOURS}


def current_risk_sql(raining: bool) -> str:
    """A road's risk now: its valid forecast score, and its live score while it rains."""
    forecast = f"CASE WHEN {FORECAST_VALID} THEN forecast_flood_probability ELSE 0 END"
    return f"GREATEST({forecast}, ai_flood_probability)" if raining else forecast


async def risky_segment_features(session: AsyncSession, raining: bool) -> FeatureCollection:
    """Segment hazards for drivers.

    While it rains: chronic basins, roads an operator has confirmed flooded before (known
    flood spots, whatever their terrain score), and roads the model scores >= 0.70 now. At
    any time:
    roads the forecast scores >= 0.70 ("possible flooding"), until shortly after their
    worst forecast hour.
    """
    forecast = f"(forecast_flood_probability >= :fc_cut AND {FORECAST_VALID})"
    where = (
        f"basin_risk_score > :basin_cut OR known_flood_count > 0 "
        f"OR ai_flood_probability >= :ai_cut OR {forecast}"
        if raining
        else forecast
    )
    return await segment_features(
        session, where, {"fc_cut": FORECAST_HAZARD_FROM, **FORECAST_PARAMS}
    )


# Drivers' AI risk layer: roads from this risk (forecast or live), the field-check floor.
AI_RISK_FROM = FIELD_CHECK_FROM
AI_RISK_LIMIT = 500


async def ai_risk_features(session: AsyncSession, raining: bool) -> FeatureCollection:
    """The AI's flood risk for drivers, one line per road from AI_RISK_FROM, worst first:
    forecast_risk (next 24 h, while its worst hour is ahead or just passed), now_risk (the
    live score, only while it rains) and confirmed: a driver, Mawasim or an operator reports
    water on the road right now (not just an unconfirmed machine signal)."""
    forecast = f"CASE WHEN {FORECAST_VALID} THEN forecast_flood_probability ELSE 0 END"
    now = "ai_flood_probability" if raining else "0"
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(geom)::json AS geometry, 'ai_risk' AS hazard_type,
                   segment_id, road_name,
                   ({forecast})::float AS forecast_risk, forecast_peak_at,
                   ({now})::float AS now_risk,
                   EXISTS (
                       SELECT 1 FROM flood_reports r
                       WHERE r.is_active AND r.segment_id = road_segments.segment_id
                         AND NOT ({UNCONFIRMED_MACHINE_REPORT})
                   ) AS confirmed
            FROM road_segments
            WHERE GREATEST({forecast}, {now}) >= :from
            ORDER BY GREATEST({forecast}, {now}) DESC
            LIMIT :limit
            """
        ),
        {"from": AI_RISK_FROM, "limit": AI_RISK_LIMIT, **FORECAST_PARAMS},
    )
    return rows_to_feature_collection(rows.mappings())


async def field_check_segments(session: AsyncSession, raining: bool) -> FeatureCollection:
    """The operator's field-check list: roads most likely to flood now or in the next 24 h.

    Ranked by risk (forecast, and the live score while it rains), from FIELD_CHECK_FROM,
    leaving out roads checked in the last VERIFY_COOLDOWN_HOURS.
    """
    risk = current_risk_sql(raining)
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(geom)::json AS geometry, segment_id, road_name,
                   basin_risk_score::float, ai_flood_probability::float,
                   min_elevation::float, max_elevation::float,
                   forecast_flood_probability::float, forecast_peak_at,
                   ({risk})::float AS risk,
                   last.verified_at AS last_verified_at,
                   last.actual_verified_state AS last_verified_flooded
            FROM road_segments
            LEFT JOIN LATERAL (
                SELECT v.verified_at, v.actual_verified_state FROM ai_field_verifications v
                WHERE v.segment_id = road_segments.segment_id
                ORDER BY v.verified_at DESC LIMIT 1
            ) last ON TRUE
            WHERE ({risk}) >= :from
              AND (last.verified_at IS NULL
                   OR last.verified_at <= NOW() - make_interval(hours => :cooldown))
            ORDER BY risk DESC, basin_risk_score DESC
            LIMIT :limit
            """
        ),
        {
            "from": FIELD_CHECK_FROM,
            "cooldown": VERIFY_COOLDOWN_HOURS,
            "limit": FIELD_CHECK_LIMIT,
            **FORECAST_PARAMS,
        },
    )
    return rows_to_feature_collection(rows.mappings())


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


async def recheck_segments(session: AsyncSession) -> FeatureCollection:
    """Roads with a flood spot on the map that nobody has seen for RECHECK_AFTER_HOURS or more:
    "still flooded?" checks, longest unseen first. Floodwater here rarely drains, so spots
    stay until someone confirms them gone; this list is how an operator clears them.

    A spot's last sighting is its latest confirmation (driver, Mawasim or operator).
    Unconfirmed machine signals are left out: they are in the verification queue.
    """
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(s.geom)::json AS geometry, s.segment_id, s.road_name,
                   s.basin_risk_score::float, s.ai_flood_probability::float,
                   s.min_elevation::float, s.max_elevation::float,
                   s.forecast_flood_probability::float, s.forecast_peak_at,
                   s.known_flood_count, r.field_verified_at, r.last_seen_at,
                   r.still_there::float AS still_there,
                   r.max_severity AS severity_level, r.reports AS active_reports
            FROM road_segments s
            JOIN (
                SELECT segment_id, MAX(field_verified_at) AS field_verified_at,
                       MAX(GREATEST(last_confirmed_at, field_verified_at)) AS last_seen_at,
                       MAX(confidence_score) AS still_there,
                       MAX(severity_level) AS max_severity, COUNT(*) AS reports
                FROM flood_reports
                WHERE is_active AND segment_id IS NOT NULL
                  AND NOT ({UNCONFIRMED_MACHINE_REPORT})
                GROUP BY segment_id
            ) r USING (segment_id)
            WHERE r.last_seen_at <= NOW() - make_interval(hours => :after)
            ORDER BY r.last_seen_at
            """
        ),
        {"after": RECHECK_AFTER_HOURS},
    )
    return rows_to_feature_collection(rows.mappings())


# A known flood spot counts as flooded now when an active, seen report (not an unconfirmed
# machine signal) sits within this distance of it, or is linked to it.
KNOWN_SPOT_ACTIVE_WITHIN_M = 50


async def known_spot_features(
    session: AsyncSession, include_notes: bool = False, limit: int = 2000
) -> FeatureCollection:
    """Every known flood spot (migration 011): places people reported or operators confirmed
    flooded, kept after the reports are cleared. `active_now` says whether water is on the
    live map there right now; cleared spots are historical reference markers.
    Notes are operator and citizen free text, so only the admin feed includes them.
    """
    notes = "k.notes," if include_notes else ""
    rows = await session.execute(
        text(
            f"""
            SELECT ST_AsGeoJSON(k.geom)::json AS geometry, 'known_spot' AS hazard_type,
                   k.spot_id::text AS spot_id, k.segment_id, s.road_name, k.max_severity,
                   k.times_reported, k.times_confirmed_flooded, k.last_reported_at,
                   k.last_confirmed_flooded_at, k.last_flooded_at, k.created_at, {notes}
                   s.distance_to_coast_km::float AS distance_to_coast_km,
                   s.near_lowland_or_sabkha, s.is_underpass_or_ford,
                   EXISTS (
                       SELECT 1 FROM flood_reports r
                       WHERE r.is_active AND NOT ({UNCONFIRMED_MACHINE_REPORT})
                         AND (r.known_spot_id = k.spot_id
                              OR ST_DWithin(r.geom::geography, k.geom::geography, :near))
                   ) AS active_now
            FROM known_flood_spots k
            LEFT JOIN road_segments s USING (segment_id)
            ORDER BY k.last_flooded_at DESC
            LIMIT :limit
            """
        ),
        {"near": KNOWN_SPOT_ACTIVE_WITHIN_M, "limit": limit},
    )
    return rows_to_feature_collection(rows.mappings())
