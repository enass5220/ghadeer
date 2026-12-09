"""Terrain similarity to roads that really flooded, so look-alike roads are flagged in rain.

With only a handful of real Misrata floods, the XGBoost model mostly knows the synthetic
hydrology rules. This adds a direct, explainable signal: how closely a road's terrain
matches a road citizens or operators confirmed flooded: its dip, slope, upstream catchment,
distance to the coast, and whether it is an underpass/ford or beside a sabkha. (Two flat
Coastal Highway spots that flooded with dips of only 0.4-1.1 m look alike mostly through the
coast and sabkha columns.)

Training (`fit_terrain_profile`): every real flooded row is a prototype, described by its
terrain features (TERRAIN_COLUMNS). Each feature is standardised with the mean and spread
of the real roads in the dataset (the flooded ones and the sampled unflooded ones), so a
metre of dip and a percent of slope weigh the same.

Inference (`terrain_similarity`): for each road, d = root-mean-square standardised distance
to the nearest prototype, and

    similarity = exp(-KERNEL * d^2)        1 = identical terrain, ~0.6 at d = 0.5

During rain (`blend`), the flood probability becomes

    p = max(p_model, ALPHA * similarity * rain_match)
    rain_match = min(1, current 3h rain / median 3h rain when the prototypes flooded)

so a road with a near-identical profile, in a storm as strong as the one that flooded its
twin, reaches ALPHA (0.9), above the 0.70 hazard threshold; weaker rain or a looser match
lowers it. With no rain, rain_match = 0 and the model alone decides.

The profile is saved in the model's metadata, so the backend applies the same numbers.
"""

from typing import Any

import numpy as np
import pandas as pd

from floodml.features import LABEL_COLUMN

TERRAIN_COLUMNS = [
    "basin_risk_score",
    "min_elevation_m",
    "elevation_relief_m",
    "slope_pct",
    "upstream_catchment_score",
    "distance_to_coast_km",
    "near_lowland_or_sabkha",
    "is_underpass_or_ford",
]
# Smallest spread used to standardise each feature, so near-identical sample roads do not
# make tiny terrain differences look huge.
STD_FLOOR = {
    "basin_risk_score": 5.0,
    "min_elevation_m": 2.0,
    "elevation_relief_m": 0.5,
    "slope_pct": 0.5,
    "upstream_catchment_score": 5.0,
    "distance_to_coast_km": 1.0,
    "near_lowland_or_sabkha": 0.5,
    "is_underpass_or_ford": 0.5,
}
KERNEL = 2.0
ALPHA = 0.9
MIN_STORM_RAIN_3H_MM = 1.0  # reference storm floor: below this, any real shower matches
MIN_REAL_ROWS_FOR_SCALE = 5


def fit_terrain_profile(df: pd.DataFrame) -> dict[str, Any] | None:
    """Prototypes and scaling from the real flooded rows; None if there are none."""
    if "source" not in df:
        return None
    real = df[df["source"] != "synthetic"]
    pos = real[real[LABEL_COLUMN].astype(bool)]
    if pos.empty:
        return None
    ref = real if len(real) >= MIN_REAL_ROWS_FOR_SCALE else df
    mean = ref[TERRAIN_COLUMNS].astype(float).mean()
    std = ref[TERRAIN_COLUMNS].astype(float).std(ddof=0).fillna(0.0)
    std = pd.Series({c: max(float(std[c]), STD_FLOOR[c]) for c in TERRAIN_COLUMNS})
    z = ((pos[TERRAIN_COLUMNS].astype(float) - mean) / std).round(4)
    prototypes = z.drop_duplicates().to_numpy().tolist()  # one per distinct flooded road
    storm = float(pos["precipitation_3h_mm"].astype(float).median())
    return {
        "columns": TERRAIN_COLUMNS,
        "mean": [round(float(mean[c]), 4) for c in TERRAIN_COLUMNS],
        "std": [round(float(std[c]), 4) for c in TERRAIN_COLUMNS],
        "prototypes": prototypes,
        "prototype_count": len(prototypes),
        "kernel": KERNEL,
        "alpha": ALPHA,
        "storm_precipitation_3h_mm": round(max(storm, MIN_STORM_RAIN_3H_MM), 2),
    }


def terrain_similarity(profile: dict[str, Any] | None, X: pd.DataFrame) -> np.ndarray:
    """0-1 similarity of each row's terrain to the nearest confirmed flood prototype."""
    if not profile or not profile.get("prototypes"):
        return np.zeros(len(X))
    cols = profile["columns"]
    Z = (X[cols].to_numpy(dtype=float) - np.array(profile["mean"])) / np.array(profile["std"])
    P = np.array(profile["prototypes"], dtype=float)
    d2 = ((Z[:, None, :] - P[None, :, :]) ** 2).mean(axis=2).min(axis=1)
    return np.exp(-float(profile["kernel"]) * d2)


def rain_match(profile: dict[str, Any] | None, X: pd.DataFrame) -> np.ndarray:
    if not profile:
        return np.zeros(len(X))
    p3 = X["precipitation_3h_mm"].to_numpy(dtype=float)
    p1 = X["precipitation_1h_mm"].to_numpy(dtype=float)
    match = np.clip(p3 / float(profile["storm_precipitation_3h_mm"]), 0.0, 1.0)
    return np.where((p1 > 0) | (p3 > 0), match, 0.0)


def blend(
    p_model: np.ndarray, profile: dict[str, Any] | None, X: pd.DataFrame
) -> tuple[np.ndarray, np.ndarray]:
    """(final probability, terrain similarity) for each row."""
    sim = terrain_similarity(profile, X)
    if not profile:
        return np.asarray(p_model, dtype=float), sim
    boost = float(profile["alpha"]) * sim * rain_match(profile, X)
    return np.maximum(np.asarray(p_model, dtype=float), boost), sim
