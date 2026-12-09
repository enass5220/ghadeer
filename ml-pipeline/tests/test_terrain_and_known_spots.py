"""Drainage/coastal terrain features and known flood spots in the training data."""

from datetime import UTC, datetime

import pandas as pd

from floodml.data import RealTables, synthetic_dataset
from floodml.dataset import assemble, known_spot_rows
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN, build_features, feature_row

STORM = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)


def test_terrain_features_default_to_a_plain_inland_road():
    row = feature_row({"basin_risk_score": 10})
    assert row["is_underpass_or_ford"] == 0.0
    assert row["upstream_catchment_score"] == 0.0
    assert row["distance_to_coast_km"] == 10.0
    assert row["near_lowland_or_sabkha"] == 0.0


def test_terrain_features_are_clamped_and_booleans_become_0_1():
    row = feature_row(
        {
            "is_underpass_or_ford": True,
            "upstream_catchment_score": 140,
            "distance_to_coast_km": 99.0,
            "near_lowland_or_sabkha": pd.NA,
        }
    )
    assert row["is_underpass_or_ford"] == 1.0
    assert row["upstream_catchment_score"] == 100.0
    assert row["distance_to_coast_km"] == 30.0
    assert row["near_lowland_or_sabkha"] == 0.0


def test_synthetic_data_floods_more_at_underpasses_and_sabkha_in_rain():
    df = synthetic_dataset(20000, seed=3)
    wet = df[df["precipitation_3h_mm"] > 10]
    rate = lambda m: wet.loc[m, LABEL_COLUMN].mean()  # noqa: E731
    assert rate(wet["is_underpass_or_ford"]) > rate(~wet["is_underpass_or_ford"])
    assert rate(wet["near_lowland_or_sabkha"]) > rate(~wet["near_lowland_or_sabkha"])
    X = build_features(df)
    assert list(X.columns) == FEATURE_COLUMNS


def _spots(*segments: int) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "spot_id": [f"k{s}" for s in segments],
            "segment_id": list(segments),
            "event_at": [STORM] * len(segments),
            "basin_risk_score": 20.0,
            "min_elevation": 3.0,
            "max_elevation": 3.5,
            "length_m": 200.0,
            "distance_to_coast_km": 0.4,
            "near_lowland_or_sabkha": True,
            "stored_precipitation_1h_mm": 9.0,
            "stored_precipitation_24h_mm": 30.0,
            "soil_moisture_m3m3": 0.4,
        }
    )


def test_known_spots_only_add_roads_nothing_else_records_flooded():
    reports = pd.DataFrame({"segment_id": [1, 2], LABEL_COLUMN: [True, False]})
    out = known_spot_rows(_spots(1, 2, 3, 3), [reports])
    assert sorted(out["segment_id"]) == [2, 3]  # 1 already a positive; 3 once
    assert out["source"].eq("known_spot").all() and out[LABEL_COLUMN].all()


def test_known_spots_become_weighted_positives():
    empty = pd.DataFrame(columns=["segment_id", "event_at", LABEL_COLUMN])
    segments = pd.DataFrame(
        {
            "segment_id": [10, 11, 12],
            "basin_risk_score": 5.0,
            "min_elevation": 15.0,
            "max_elevation": 16.0,
            "length_m": 200.0,
            "negative_candidate": True,
        }
    )
    tables = RealTables(empty, pd.DataFrame(), segments, _spots(7))
    df = assemble(None, False, tables=tables, fetch_weather=None, negatives_per_positive=2)
    spot = df[df["source"] == "known_spot"]
    assert len(spot) == 1 and spot["sample_weight"].iloc[0] == 5.0
    assert spot["precipitation_1h_mm"].iloc[0] == 9.0  # stored weather fallback
    assert spot["near_lowland_or_sabkha"].iloc[0] == 1.0
    assert spot["distance_to_coast_km"].iloc[0] == 0.4
    assert (df["source"] == "hard_negative").sum() == 2
