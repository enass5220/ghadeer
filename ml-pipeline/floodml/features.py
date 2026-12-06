"""Feature engineering shared by training and (later) backend inference.

Keep FEATURE_COLUMNS in sync with what the backend feeds the model at runtime.
"""

from collections.abc import Sequence
from typing import Any

import numpy as np
import pandas as pd

FEATURE_COLUMNS: list[str] = [
    "basin_risk_score",  # static topographic sink score, 0-100
    "elevation_relief_m",  # max_elevation - min_elevation along the segment
    "sag_depth_m",  # how far the lowest point sits below both segment ends
    "max_grade_pct",  # steepest grade between profile samples
    "min_elevation_m",
    "baseline_speed_kmh",
    "precipitation_1h_mm",
    "precipitation_24h_mm",
    "rain_intensity_ratio",  # 1h share of the 24h total: flashiness of the storm
]

LABEL_COLUMN = "actual_verified_state"


def profile_features(profile: Sequence[dict[str, Any]] | None) -> dict[str, float]:
    """Terrain features from an elevation profile [{dist_m, elevation_m}, ...]."""
    if not profile or len(profile) < 2:
        return {"sag_depth_m": 0.0, "max_grade_pct": 0.0}
    pts = sorted(profile, key=lambda p: float(p["dist_m"]))
    dist = np.array([float(p["dist_m"]) for p in pts])
    elev = np.array([float(p["elevation_m"]) for p in pts])
    sag = max(0.0, min(elev[0], elev[-1]) - float(elev.min()))
    step = np.diff(dist)
    grades = np.abs(np.diff(elev)[step > 0] / step[step > 0]) * 100 if (step > 0).any() else [0.0]
    return {"sag_depth_m": round(sag, 3), "max_grade_pct": round(float(np.max(grades)), 3)}


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add engineered columns to a frame with segment + rainfall columns.

    Expected input columns: basin_risk_score, min_elevation, max_elevation,
    baseline_speed_kmh, elevation_profile, precipitation_1h_mm, precipitation_24h_mm.
    """
    out = pd.DataFrame(index=df.index)
    out["basin_risk_score"] = df["basin_risk_score"].astype(float).fillna(0.0)
    out["min_elevation_m"] = df["min_elevation"].astype(float)
    out["elevation_relief_m"] = (df["max_elevation"].astype(float) - out["min_elevation_m"]).fillna(
        0.0
    )
    terrain = df["elevation_profile"].apply(profile_features).apply(pd.Series)
    out["sag_depth_m"] = terrain["sag_depth_m"]
    out["max_grade_pct"] = terrain["max_grade_pct"]
    out["baseline_speed_kmh"] = df["baseline_speed_kmh"].astype(float).fillna(50.0)
    p1 = df["precipitation_1h_mm"].astype(float).fillna(0.0)
    p24 = df["precipitation_24h_mm"].astype(float).fillna(0.0)
    out["precipitation_1h_mm"] = p1
    out["precipitation_24h_mm"] = p24
    out["rain_intensity_ratio"] = np.where(p24 > 0, p1 / p24.where(p24 > 0, 1), 0.0)
    return out[FEATURE_COLUMNS]
