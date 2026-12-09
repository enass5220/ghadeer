"""Training data: ground-truth verifications from PostGIS, and a synthetic bootstrap."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

# Terrain columns every real row carries, from its road segment.
_SEGMENT_TERRAIN = """
       s.basin_risk_score::float AS basin_risk_score,
       s.min_elevation::float AS min_elevation, s.max_elevation::float AS max_elevation,
       ST_Length(s.geom::geography) AS length_m,
       s.is_underpass_or_ford, s.upstream_catchment_score::float AS upstream_catchment_score,
       s.distance_to_coast_km::float AS distance_to_coast_km, s.near_lowland_or_sabkha"""

# Soil moisture and rain from the stored poll closest to an event (within 3 hours): the
# fallback when the Open-Meteo history backfill is unavailable.
_STORED_WEATHER = """
LEFT JOIN LATERAL (
    SELECT o.soil_moisture_m3m3::float AS soil_moisture_m3m3,
           o.precipitation_mm_h::float AS stored_precipitation_1h_mm,
           o.precipitation_24h_mm::float AS stored_precipitation_24h_mm
    FROM weather_observations o
    WHERE o.observed_at BETWEEN {t} - interval '3 hours' AND {t} + interval '3 hours'
    ORDER BY abs(extract(epoch FROM o.observed_at - {t}))
    LIMIT 1
) w ON TRUE"""

# Operator ground truth: each verification with its segment's terrain, the rain the operator
# logged, and the location used to backfill the rest of the weather. Drivers' agreed "dry"
# answers on AI-flagged roads join them as "not flooded" rows.
VERIFICATIONS_SQL = f"""
SELECT v.verification_id::text AS verification_id, v.segment_id, v.verified_at,
       v.verified_at AS event_at,
       v.precipitation_1h_mm::float AS precipitation_1h_mm,
       v.precipitation_24h_mm::float AS precipitation_24h_mm,
       v.actual_verified_state,
       ST_Y(ST_Centroid(s.geom)) AS latitude, ST_X(ST_Centroid(s.geom)) AS longitude,
       {_SEGMENT_TERRAIN},
       w.soil_moisture_m3m3
FROM ai_field_verifications v
JOIN road_segments s USING (segment_id)
{_STORED_WEATHER.format(t="v.verified_at")}
WHERE v.ready_for_training
UNION ALL
-- Drivers saying an AI-flagged road was dry or a wrong alert (migration 012), as "not
-- flooded" rows, when another driver said the same within 6 hours and nobody (driver,
-- Mawasim or operator) reported or confirmed water on that road in that time.
SELECT f.feedback_id::text, f.segment_id, f.created_at, f.created_at,
       f.precipitation_1h_mm::float, f.precipitation_24h_mm::float, FALSE,
       ST_Y(ST_Centroid(s.geom)), ST_X(ST_Centroid(s.geom)),
       {_SEGMENT_TERRAIN},
       w.soil_moisture_m3m3
FROM driver_ai_feedback f
JOIN road_segments s USING (segment_id)
{_STORED_WEATHER.format(t="f.created_at")}
WHERE EXISTS (
          SELECT 1 FROM driver_ai_feedback o
          WHERE o.segment_id = f.segment_id AND o.feedback_id <> f.feedback_id
            AND o.created_at BETWEEN f.created_at - interval '6 hours'
                                 AND f.created_at + interval '6 hours')
  AND NOT EXISTS (
          SELECT 1 FROM flood_reports r
          WHERE r.segment_id = f.segment_id
            AND r.source_type IN ('crowd_report', 'external_feed')
            AND r.created_at BETWEEN f.created_at - interval '6 hours'
                                 AND f.created_at + interval '6 hours')
  AND NOT EXISTS (
          SELECT 1 FROM ai_field_verifications v
          WHERE v.segment_id = f.segment_id AND v.actual_verified_state
            AND v.verified_at BETWEEN f.created_at - interval '6 hours'
                                  AND f.created_at + interval '6 hours')
ORDER BY verified_at
"""

# How much the crowd trusted a report, on the 0-100 confidence scale, before time decay:
# it was filed at :initial (75), each later confirmation added :boost (15) and each denial
# took :penalty (25), exactly as the report API scores votes. The stored confidence_score
# cannot be used for this: the scheduler decays it towards 0 within hours of the rain
# stopping and then retires the report (is_active = FALSE), which says the water has gone,
# not that the report was wrong.
EVIDENCE_CONFIDENCE_SQL = """LEAST(100, GREATEST(0,
        :initial + :boost * GREATEST(r.confirmations_count - 1, 0)
        - :penalty * r.denials_count))"""

# Citizen flood reports as positive examples. A report is used, active or retired, when
#  * it is a crowd report (or a Mawasim report of water on a road) whose vote-based
#    confidence is at least :min_confidence,
#  * no operator verification is linked to it, or checked its road within 6 hours of it: a
#    false alarm verdict refutes the report, and a confirmed one already records the same
#    flood (that verification row is used instead, so the flood is not counted twice).
# Each report is matched to its linked road segment, or else the nearest one within :snap_m.
REPORTS_SQL = f"""
SELECT r.report_id::text AS report_id, seg.segment_id, r.created_at AS event_at,
       ST_Y(r.geom) AS latitude, ST_X(r.geom) AS longitude,
       r.confidence_score::float AS confidence_score, r.is_active,
       r.confirmations_count, r.denials_count,
       {EVIDENCE_CONFIDENCE_SQL} AS evidence_confidence,
       seg.basin_risk_score, seg.min_elevation, seg.max_elevation, seg.length_m,
       seg.is_underpass_or_ford, seg.upstream_catchment_score, seg.distance_to_coast_km,
       seg.near_lowland_or_sabkha,
       w.soil_moisture_m3m3, w.stored_precipitation_1h_mm, w.stored_precipitation_24h_mm
FROM flood_reports r
JOIN LATERAL (
    SELECT s.segment_id, {_SEGMENT_TERRAIN}
    FROM road_segments s
    WHERE s.segment_id = r.segment_id
       OR ST_DWithin(s.geom::geography, r.geom::geography, :snap_m)
    ORDER BY (s.segment_id = r.segment_id) IS TRUE DESC,
             s.geom::geography <-> r.geom::geography
    LIMIT 1
) seg ON TRUE
{_STORED_WEATHER.format(t="r.created_at")}
WHERE (r.source_type = 'crowd_report'
       -- Mawasim citizen reports of water on the road (not drainage complaints)
       OR (r.source_type = 'external_feed' AND r.external_kind IS DISTINCT FROM 'drain'))
  AND {EVIDENCE_CONFIDENCE_SQL} >= :min_confidence
  AND NOT EXISTS (
      SELECT 1 FROM ai_field_verifications v
      WHERE v.report_id = r.report_id
         OR (v.report_id IS NULL AND v.segment_id = seg.segment_id
             AND v.verified_at BETWEEN r.created_at - interval '6 hours'
                                   AND r.created_at + interval '6 hours')
  )
ORDER BY r.created_at
"""

# Every road segment's terrain, and whether it may serve as a hard negative: no flood
# evidence of any kind (a report within :buffer_m other than the model's own predictions,
# a confirmed verification, or a known flood spot within :buffer_m, which outlives cleared
# and deleted reports) has ever touched it.
SEGMENTS_SQL = f"""
SELECT s.segment_id, {_SEGMENT_TERRAIN},
       NOT EXISTS (
           SELECT 1 FROM flood_reports r
           WHERE r.source_type <> 'ai_prediction'
             AND ST_DWithin(r.geom::geography, s.geom::geography, :buffer_m)
       ) AND NOT EXISTS (
           SELECT 1 FROM ai_field_verifications v
           WHERE v.segment_id = s.segment_id AND v.actual_verified_state
       ) AND NOT EXISTS (
           SELECT 1 FROM known_flood_spots k
           WHERE k.segment_id = s.segment_id
              OR ST_DWithin(k.geom::geography, s.geom::geography, :buffer_m)
       ) AS negative_candidate
FROM road_segments s
ORDER BY s.segment_id
"""

# Known flood spots (migration 011): every place a person reported or an operator confirmed
# flooded, kept after its reports are cleared or deleted. Each is a positive at its road (or
# the nearest one within :snap_m) at the last time water was seen there, when the flood is
# corroborated: an operator confirmed it, one of its reports was trusted by the crowd, or
# (its reports deleted) several people reported it. A lone report voted down stays a spot on
# the map but does not teach the model. The dataset uses a
# spot only when no report or verification row already records a flood on that road, so a
# flood is never counted twice (dataset.known_spot_rows).
KNOWN_SPOTS_SQL = f"""
SELECT k.spot_id::text AS spot_id, seg.segment_id, k.last_flooded_at AS event_at,
       ST_Y(k.geom) AS latitude, ST_X(k.geom) AS longitude,
       k.max_severity, k.times_reported, k.times_confirmed_flooded,
       seg.basin_risk_score, seg.min_elevation, seg.max_elevation, seg.length_m,
       seg.is_underpass_or_ford, seg.upstream_catchment_score, seg.distance_to_coast_km,
       seg.near_lowland_or_sabkha,
       w.soil_moisture_m3m3, w.stored_precipitation_1h_mm, w.stored_precipitation_24h_mm
FROM known_flood_spots k
JOIN LATERAL (
    SELECT s.segment_id, {_SEGMENT_TERRAIN}
    FROM road_segments s
    WHERE s.segment_id = k.segment_id
       OR ST_DWithin(s.geom::geography, k.geom::geography, :snap_m)
    ORDER BY (s.segment_id = k.segment_id) IS TRUE DESC,
             s.geom::geography <-> k.geom::geography
    LIMIT 1
) seg ON TRUE
{_STORED_WEATHER.format(t="k.last_flooded_at")}
WHERE k.times_confirmed_flooded > 0
   -- one of its reports earned the crowd's trust (as REPORTS_SQL), ...
   OR EXISTS (SELECT 1 FROM flood_reports r
              WHERE r.known_spot_id = k.spot_id
                AND {EVIDENCE_CONFIDENCE_SQL} >= :min_confidence)
   -- ... or its reports are gone and more than one person reported it
   OR (k.times_reported >= 2
       AND NOT EXISTS (SELECT 1 FROM flood_reports r WHERE r.known_spot_id = k.spot_id))
ORDER BY k.last_flooded_at
"""

# The report API's vote arithmetic (backend/app/routers/reports.py).
REPORT_INITIAL_CONFIDENCE = 75.0
REPORT_CONFIRM_BOOST = 15.0
REPORT_DENY_PENALTY = 25.0


def sqlalchemy_sync_url(database_url: str) -> str:
    """Accept libpq, psycopg or asyncpg URLs; return a psycopg (sync) SQLAlchemy URL.

    asyncpg's `ssl=` query parameter becomes libpq's `sslmode=`.
    """
    database_url = database_url.replace("?ssl=", "?sslmode=").replace("&ssl=", "&sslmode=")
    for prefix in (
        "postgresql+asyncpg://",
        "postgresql+psycopg://",
        "postgresql://",
        "postgres://",
    ):
        if database_url.startswith(prefix):
            return "postgresql+psycopg://" + database_url[len(prefix) :]
    raise ValueError("DATABASE_URL must be a PostgreSQL URL")


def load_verifications(database_url: str) -> pd.DataFrame:
    return load_real_tables(database_url, reports=False).verifications


@dataclass
class RealTables:
    verifications: pd.DataFrame
    reports: pd.DataFrame
    segments: pd.DataFrame
    known_spots: pd.DataFrame | None = None


def load_real_tables(
    database_url: str,
    reports: bool = True,
    min_confidence: float = 60.0,
    snap_m: float = 100.0,
    negative_buffer_m: float = 150.0,
) -> RealTables:
    """Read-only: verifications, qualifying crowd reports and all segments' terrain."""
    from sqlalchemy import create_engine

    engine = create_engine(sqlalchemy_sync_url(database_url))
    try:
        with engine.connect() as conn:
            return query_real_tables(conn, reports, min_confidence, snap_m, negative_buffer_m)
    finally:
        engine.dispose()


def query_real_tables(
    conn,
    reports: bool = True,
    min_confidence: float = 60.0,
    snap_m: float = 100.0,
    negative_buffer_m: float = 150.0,
) -> RealTables:
    from sqlalchemy import text

    ver = pd.read_sql(text(VERIFICATIONS_SQL), conn)
    if not reports:
        return RealTables(ver, pd.DataFrame(), pd.DataFrame())
    rep = pd.read_sql(
        text(REPORTS_SQL),
        conn,
        params={
            "initial": REPORT_INITIAL_CONFIDENCE,
            "boost": REPORT_CONFIRM_BOOST,
            "penalty": REPORT_DENY_PENALTY,
            "min_confidence": min_confidence,
            "snap_m": snap_m,
        },
    )
    seg = pd.read_sql(text(SEGMENTS_SQL), conn, params={"buffer_m": negative_buffer_m})
    spots = pd.read_sql(
        text(KNOWN_SPOTS_SQL),
        conn,
        params={
            "snap_m": snap_m,
            "initial": REPORT_INITIAL_CONFIDENCE,
            "boost": REPORT_CONFIRM_BOOST,
            "penalty": REPORT_DENY_PENALTY,
            "min_confidence": min_confidence,
        },
    )
    return RealTables(ver, rep, seg, spots)


def mark_trained(database_url: str, verification_ids: list[str]) -> int:
    """Stamp verifications consumed by a training run (they stay usable for later runs)."""
    if not verification_ids:
        return 0
    from sqlalchemy import create_engine, text

    engine = create_engine(sqlalchemy_sync_url(database_url))
    try:
        with engine.begin() as conn:
            res = conn.execute(
                text(
                    "UPDATE ai_field_verifications SET trained_at = NOW() "
                    "WHERE verification_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": verification_ids},
            )
            return res.rowcount
    finally:
        engine.dispose()


def synthetic_dataset(n: int = 5000, seed: int = 7) -> pd.DataFrame:
    """Hydrology-rule bootstrap data so the model works before real storms are verified.

    Flooding is likely when heavy rain (now and over the past day) meets a deep basin,
    low ground and saturated soil, an underpass or ford, a large upstream catchment, flat
    coastal ground or a nearby sabkha. Steep approaches funnel runoff into the low point.
    Rainfall is drawn mostly dry/light with a long tail of storms, as in real climates.
    """
    rng = np.random.default_rng(seed)
    basin = np.clip(rng.beta(1.3, 2.5, n) * 100, 0, 100)
    min_elev = rng.uniform(2, 30, n)
    relief = np.clip(rng.gamma(1.5, 1.0, n) * (0.5 + basin / 60), 0, 12)
    length = rng.uniform(120, 1500, n)
    wet = rng.uniform(0, 1, n) < 0.55  # share of samples taken during rain
    p24 = np.where(wet, rng.gamma(1.3, 25, n), rng.gamma(0.4, 2, n))
    p1 = np.where(wet, np.clip(p24 * rng.beta(1.5, 5, n), 0, None), rng.gamma(0.2, 0.5, n))
    p1 = np.minimum(p1, p24)
    # The 3h burst sits between the two. Its own generator leaves the other draws unchanged.
    p3 = p1 + (p24 - p1) * np.random.default_rng(seed + 1).beta(1.5, 4, n)
    # Rain 1 to 3 days earlier, from its own generator so the draws above are unchanged.
    # Two in five samples follow a storm; for dry samples that is standing water time.
    rng72 = np.random.default_rng(seed + 2)
    earlier = np.where(rng72.uniform(0, 1, n) < 0.4, rng72.gamma(1.2, 25, n), 0.0)
    p72 = p24 + earlier
    soil = np.clip(0.08 + 0.004 * p24 + 0.0015 * earlier + rng.normal(0, 0.06, n), 0.03, 0.55)
    slope_pct = relief / length * 100

    logit = (
        -8.0
        + 0.045 * basin
        + 0.10 * p1
        + 0.02 * (p3 - p1)
        + 0.022 * p24
        # standing water: earlier rain still pooled, mostly in basins and low ground
        + 0.02 * earlier * (0.25 + basin / 100 + np.clip(12 - min_elev, 0, 10) / 20)
        + 6.0 * soil
        - 0.07 * (min_elev - 12)
        + 0.25 * slope_pct
    )
    # Drainage and coastal terrain, from their own generator so the draws above are unchanged.
    # Water collects where the road dips under something or fords a wadi, below higher
    # ground that drains to it, on flat coastal ground that drains slowly to the sea, and
    # beside sabkha (salt flats that hold water for days). Only rain sets them off.
    rngt = np.random.default_rng(seed + 3)
    underpass = rngt.uniform(0, 1, n) < 0.05
    catchment = np.clip(rngt.beta(1.2, 4.0, n) * 100 + basin * 0.25, 0, 100)
    coast_km = np.clip(rngt.gamma(1.4, 3.0, n), 0.05, 30)
    sabkha = rngt.uniform(0, 1, n) < np.where(coast_km < 3, 0.25, 0.06)
    coastal_flat = (coast_km < 2) & (relief < 1.5)
    rain_gate = 1 - np.exp(-p3 / 5.0)  # 0 when dry, ~1 in a heavy 3 h burst
    logit = (
        logit
        + rain_gate * (1.8 * underpass + 0.02 * catchment + 1.0 * sabkha + 1.2 * coastal_flat)
        + 0.012 * earlier * (sabkha | coastal_flat)
    )
    prob = 1 / (1 + np.exp(-logit))
    return pd.DataFrame(
        {
            "basin_risk_score": basin,
            "min_elevation": min_elev,
            "max_elevation": min_elev + relief,
            "length_m": length,
            "is_underpass_or_ford": underpass,
            "upstream_catchment_score": catchment,
            "distance_to_coast_km": coast_km,
            "near_lowland_or_sabkha": sabkha,
            "precipitation_1h_mm": p1,
            "precipitation_3h_mm": p3,
            "precipitation_24h_mm": p24,
            "precipitation_72h_mm": p72,
            "soil_moisture_m3m3": soil,
            "actual_verified_state": rng.uniform(0, 1, n) < prob,
            "source": "synthetic",
        }
    )
