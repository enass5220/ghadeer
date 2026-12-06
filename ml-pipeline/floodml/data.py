"""Training data sources: the ai_field_verifications ground-truth log, or synthetic data."""

import numpy as np
import pandas as pd

VERIFICATIONS_SQL = """
SELECT v.verification_id, v.segment_id, v.precipitation_1h_mm, v.precipitation_24h_mm,
       v.actual_verified_state, s.basin_risk_score, s.min_elevation, s.max_elevation,
       s.baseline_speed_kmh, s.elevation_profile
FROM ai_field_verifications v
JOIN road_segments s USING (segment_id)
ORDER BY v.verified_at
"""


def load_verifications(database_url: str) -> pd.DataFrame:
    """Labelled rows from PostGIS. Accepts a libpq or SQLAlchemy URL."""
    from sqlalchemy import create_engine

    url = database_url.replace("postgresql+asyncpg://", "postgresql+psycopg://")
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    engine = create_engine(url)
    try:
        return pd.read_sql(VERIFICATIONS_SQL, engine)
    finally:
        engine.dispose()


def synthetic_dataset(n: int = 4000, seed: int = 7) -> pd.DataFrame:
    """Plausible synthetic rows to bootstrap the model before real labels accumulate.

    Flooding becomes likely when heavy short-burst rain hits a deep sag with a high
    basin score. Replace with real verifications as soon as there are enough.
    """
    rng = np.random.default_rng(seed)
    basin = rng.uniform(0, 100, n)
    min_elev = rng.uniform(3, 25, n)
    sag = np.clip(rng.gamma(1.5, 1.2, n) * (basin / 50), 0, 8)
    relief = sag + rng.uniform(0, 2, n)
    p24 = rng.gamma(1.2, 18, n)
    p1 = np.clip(p24 * rng.beta(2, 5, n), 0, None)
    length = rng.uniform(150, 1200, n)
    profiles = [
        [
            {"dist_m": 0.0, "elevation_m": me + s},
            {"dist_m": round(L / 2, 1), "elevation_m": me},
            {"dist_m": round(L, 1), "elevation_m": me + s + rng.uniform(-0.3, 0.3)},
        ]
        for me, s, L in zip(min_elev, sag, length, strict=True)
    ]
    logit = -7.0 + 0.035 * basin + 0.45 * sag + 0.09 * p1 + 0.02 * p24 - 0.05 * (min_elev - 10)
    prob = 1 / (1 + np.exp(-logit))
    return pd.DataFrame(
        {
            "basin_risk_score": basin,
            "min_elevation": min_elev,
            "max_elevation": min_elev + relief,
            "baseline_speed_kmh": rng.choice([30, 40, 50, 60, 80], n).astype(float),
            "elevation_profile": profiles,
            "precipitation_1h_mm": p1,
            "precipitation_24h_mm": p24,
            "actual_verified_state": rng.uniform(0, 1, n) < prob,
        }
    )
