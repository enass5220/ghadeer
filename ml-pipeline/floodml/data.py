"""Training data: ground-truth verifications from PostGIS, and a synthetic bootstrap."""

import numpy as np
import pandas as pd

# Each verification joined with its segment's terrain and the soil moisture observed
# closest to the verification time (within 3 hours).
VERIFICATIONS_SQL = """
SELECT v.verification_id::text AS verification_id, v.segment_id, v.verified_at,
       v.precipitation_1h_mm::float AS precipitation_1h_mm,
       v.precipitation_24h_mm::float AS precipitation_24h_mm,
       v.actual_verified_state,
       s.basin_risk_score::float AS basin_risk_score,
       s.min_elevation::float AS min_elevation, s.max_elevation::float AS max_elevation,
       ST_Length(s.geom::geography) AS length_m,
       w.soil_moisture_m3m3::float AS soil_moisture_m3m3
FROM ai_field_verifications v
JOIN road_segments s USING (segment_id)
LEFT JOIN LATERAL (
    SELECT o.soil_moisture_m3m3 FROM weather_observations o
    WHERE o.soil_moisture_m3m3 IS NOT NULL
      AND o.observed_at BETWEEN v.verified_at - interval '3 hours'
                            AND v.verified_at + interval '3 hours'
    ORDER BY abs(extract(epoch FROM o.observed_at - v.verified_at))
    LIMIT 1
) w ON TRUE
WHERE v.ready_for_training
ORDER BY v.verified_at
"""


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
    from sqlalchemy import create_engine

    engine = create_engine(sqlalchemy_sync_url(database_url))
    try:
        return pd.read_sql(VERIFICATIONS_SQL, engine)
    finally:
        engine.dispose()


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
    low ground and saturated soil. Steep approaches funnel runoff into the low point.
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
    soil = np.clip(0.08 + 0.004 * p24 + rng.normal(0, 0.06, n), 0.03, 0.55)
    slope_pct = relief / length * 100

    logit = (
        -8.0
        + 0.045 * basin
        + 0.10 * p1
        + 0.022 * p24
        + 6.0 * soil
        - 0.07 * (min_elev - 12)
        + 0.25 * slope_pct
    )
    prob = 1 / (1 + np.exp(-logit))
    return pd.DataFrame(
        {
            "basin_risk_score": basin,
            "min_elevation": min_elev,
            "max_elevation": min_elev + relief,
            "length_m": length,
            "precipitation_1h_mm": p1,
            "precipitation_24h_mm": p24,
            "soil_moisture_m3m3": soil,
            "actual_verified_state": rng.uniform(0, 1, n) < prob,
            "source": "synthetic",
        }
    )
