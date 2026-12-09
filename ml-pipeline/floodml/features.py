"""Feature engineering shared by training (ml-pipeline) and inference (backend).

Both sides call `feature_row` on the same inputs, so there is one definition of every
feature. Keep FEATURE_COLUMNS stable: the exported model records it and refuses to load
against a different list.
"""

from collections.abc import Iterable, Mapping
from typing import Any

import pandas as pd

FEATURE_COLUMNS: list[str] = [
    "basin_risk_score",  # topographic sink score, 0-100
    "min_elevation_m",
    "max_elevation_m",
    "elevation_relief_m",  # max - min along the segment
    "slope_pct",  # relief / segment length * 100
    "precipitation_1h_mm",
    "precipitation_3h_mm",  # short burst: Misrata's flash floods follow intense showers
    "precipitation_24h_mm",
    # rain over the last 3 days: water lingers in low roads for days after a storm
    "precipitation_72h_mm",
    "soil_moisture_m3m3",  # topsoil saturation: wet ground cannot absorb more rain
    "rain_intensity_ratio",  # 1h share of the 24h total: how flashy the storm is
    # drainage and coastal terrain (backend/scripts/enrich_terrain.py, migration 011)
    "is_underpass_or_ford",  # 1 if the road dips under something or fords a wadi
    "upstream_catchment_score",  # 0-100: higher ground within 250 m sloping to the low point
    "distance_to_coast_km",  # flat coastal ground drains slowly to the sea
    "near_lowland_or_sabkha",  # 1 within 500 m of a sabkha, wetland or lowland basin
]

LABEL_COLUMN = "actual_verified_state"

# Used when a value is missing (e.g. a verification logged without soil moisture).
DEFAULTS = {
    "basin_risk_score": 0.0,
    "min_elevation": 10.0,
    "max_elevation": 10.0,
    "length_m": 100.0,
    "precipitation_1h_mm": 0.0,
    "precipitation_3h_mm": 0.0,
    "precipitation_24h_mm": 0.0,
    "precipitation_72h_mm": 0.0,
    "soil_moisture_m3m3": 0.25,
    "is_underpass_or_ford": 0.0,
    "upstream_catchment_score": 0.0,
    # unknown (no coastline loaded yet): treat as inland, so the feature adds nothing
    "distance_to_coast_km": 10.0,
    "near_lowland_or_sabkha": 0.0,
}
# Coast distances beyond this all mean "inland" to the model.
MAX_COAST_KM = 30.0


def _num(row: Mapping[str, Any], key: str) -> float:
    v = row.get(key)
    if v is None or (not isinstance(v, str | bytes) and pd.isna(v)):  # None, NaN or NA
        return float(DEFAULTS[key])
    return float(v)


def feature_row(row: Mapping[str, Any]) -> dict[str, float]:
    """Features for one (segment, weather) pair.

    Input keys: basin_risk_score, min_elevation, max_elevation, length_m,
    precipitation_1h_mm, precipitation_3h_mm, precipitation_24h_mm, precipitation_72h_mm,
    soil_moisture_m3m3, and the optional terrain keys is_underpass_or_ford,
    upstream_catchment_score, distance_to_coast_km, near_lowland_or_sabkha (missing -> DEFAULTS:
    rows from before migration 011 score as plain inland roads). Rain totals are made
    consistent: 1h <= 3h <= 24h <= 72h (a missing 3h total becomes the 1h value, a missing
    72h total the 24h value).
    """
    min_e = _num(row, "min_elevation")
    max_e = max(_num(row, "max_elevation"), min_e)
    length = max(_num(row, "length_m"), 1.0)
    p1 = max(_num(row, "precipitation_1h_mm"), 0.0)
    p3 = max(_num(row, "precipitation_3h_mm"), p1)  # 3h total includes the last hour
    p24 = max(_num(row, "precipitation_24h_mm"), p3)  # and the 24h total includes both
    p72 = max(_num(row, "precipitation_72h_mm"), p24)
    return {
        "basin_risk_score": _num(row, "basin_risk_score"),
        "min_elevation_m": min_e,
        "max_elevation_m": max_e,
        "elevation_relief_m": max_e - min_e,
        "slope_pct": (max_e - min_e) / length * 100,
        "precipitation_1h_mm": p1,
        "precipitation_3h_mm": p3,
        "precipitation_24h_mm": p24,
        "precipitation_72h_mm": p72,
        "soil_moisture_m3m3": _num(row, "soil_moisture_m3m3"),
        "rain_intensity_ratio": p1 / p24 if p24 > 0 else 0.0,
        "is_underpass_or_ford": 1.0 if _num(row, "is_underpass_or_ford") else 0.0,
        "upstream_catchment_score": min(max(_num(row, "upstream_catchment_score"), 0.0), 100.0),
        "distance_to_coast_km": min(max(_num(row, "distance_to_coast_km"), 0.0), MAX_COAST_KM),
        "near_lowland_or_sabkha": 1.0 if _num(row, "near_lowland_or_sabkha") else 0.0,
    }


def build_features(rows: pd.DataFrame | Iterable[Mapping[str, Any]]) -> pd.DataFrame:
    records = rows.to_dict("records") if isinstance(rows, pd.DataFrame) else list(rows)
    return pd.DataFrame([feature_row(r) for r in records], columns=FEATURE_COLUMNS)
