import json
import os

import numpy as np
import pandas as pd
import pytest

from evaluate_storms import (
    ablate,
    label_storm,
    lead_hours,
    leaked,
    main,
    metrics,
    query_storm,
    score_storm,
)
from floodml.data import synthetic_dataset
from floodml.dataset import assemble
from floodml.features import LABEL_COLUMN

START, END = "2026-12-12T00:00Z", "2026-12-13T00:00Z"


def test_operator_check_overrides_reports():
    df = pd.DataFrame(
        {
            "first_report_at": ["2026-12-12T03:00Z", "2026-12-12T03:00Z", None, None],
            "verified_flooded": [None, None, True, None],
            "verified_dry": [None, True, True, None],
        }
    )
    out = label_storm(df)
    assert out[LABEL_COLUMN].tolist() == [1, 0, 1, 0]
    assert out["label_source"].tolist() == ["reported", "verified_dry", "verified_flooded",
                                            "unreported"]


def test_metrics_perfect_constant_and_single_class():
    y = np.array([0, 0, 0, 1, 1])
    perfect = metrics(y, np.array([0.1, 0.2, 0.3, 0.8, 0.9]), threshold=0.5)
    assert perfect["roc_auc"] == 1.0 and perfect["r_precision"] == 1.0 and perfect["f1"] == 1.0
    # a constant score (rain-only within one storm) has no ranking skill
    assert metrics(y, np.ones(5))["roc_auc"] == 0.5
    assert metrics(np.zeros(4, dtype=int), np.arange(4))["roc_auc"] is None


def test_lead_hours_counts_only_warned_floods():
    df = pd.DataFrame(
        {
            LABEL_COLUMN: [1, 1, 0, 1],
            "first_alert_at": ["2026-12-11T20:00Z", None, "2026-12-11T20:00Z",
                               "2026-12-12T09:00Z"],
            "first_report_at": ["2026-12-12T02:00Z", "2026-12-12T02:00Z", None,
                                "2026-12-12T08:00Z"],  # alerted after the report: no lead
        }
    )
    assert lead_hours(df) == [6.0]


def _storm(name="s1", n=200, seed=3, trained_at="2026-12-01T00:00Z"):
    df = synthetic_dataset(n, seed)
    df[LABEL_COLUMN] = df[LABEL_COLUMN].astype(int)
    rng = np.random.default_rng(seed)
    return df.assign(
        storm_name=name, storm_start=START, storm_end=END, source="storm",
        model_forecast=np.clip(df[LABEL_COLUMN] * 0.5 + rng.uniform(0, 0.5, n), 0, 1),
        model_observed=np.nan, known_spot=False, first_alert_at=None, first_report_at=None,
        forecast_model_trained_at=trained_at,
    )


def test_score_storm_ranks_model_above_rain_only():
    res = score_storm(_storm(), threshold=0.5)
    assert res["model_forecast"]["roc_auc"] > res["rain_only"]["roc_auc"]
    assert "model_observed" not in res  # no live snapshots in this storm
    assert "brier" in res["model_forecast"] and "brier" not in res["elevation_only"]


def test_leak_check():
    assert not leaked(_storm())
    assert leaked(_storm(trained_at="2026-12-12T06:00Z"))


def test_cli_score_pools_storms(tmp_path):
    files = []
    for name, seed in (("a", 1), ("b", 2)):
        files.append(str(tmp_path / f"{name}.csv"))
        _storm(name, seed=seed).to_csv(files[-1], index=False)
    out = tmp_path / "r.json"
    assert main(["score", *files, "--json", str(out)]) == 0
    assert set(json.loads(out.read_text())) == {"a", "b", "pooled"}


def test_ablate_runs_every_variant():
    train_df = assemble(None, True, synthetic_rows=300)
    res = ablate(train_df, [_storm(n=120)])
    assert set(res["s1"]) == {"full", "no_crowd_labels", "no_coastal_sabkha"}
    assert res["s1"]["full"]["roc_auc"] is not None


DB_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.skipif(not DB_URL, reason="set TEST_DATABASE_URL to a migrated PostGIS database")
def test_export_labels_storm_from_snapshots_reports_and_checks():
    from sqlalchemy import create_engine, text

    from floodml.data import sqlalchemy_sync_url

    engine = create_engine(sqlalchemy_sync_url(DB_URL))
    conn = engine.connect()
    trans = conn.begin()
    try:
        conn.execute(text(
            "DELETE FROM ai_field_verifications; DELETE FROM flood_reports; "
            "DELETE FROM known_flood_spots; DELETE FROM storm_snapshot_runs; "
            "DELETE FROM weather_observations; DELETE FROM road_segments"
        ))
        ids = [
            conn.execute(text(
                "INSERT INTO road_segments (road_name, geom, min_elevation, max_elevation) "
                "VALUES (:n, ST_GeomFromText(:wkt, 4326), :e, :e + 2) RETURNING segment_id"
            ), {"n": f"s{i}", "e": 3 + i, "wkt": f"LINESTRING({15 + i * 0.01} 32.37, "
                f"{15.001 + i * 0.01} 32.37)"}).scalar_one()
            for i in range(3)
        ]
        # a forecast run 6 h before the storm, flagging road 0 only
        run = conn.execute(text(
            "INSERT INTO storm_snapshot_runs (phase, taken_at, model_trained_at) "
            "VALUES ('forecast', '2026-12-11T18:00Z', '2026-12-01T00:00Z') RETURNING run_id"
        )).scalar_one()
        for sid, p in zip(ids, (0.8, 0.2, 0.1), strict=True):
            conn.execute(text("INSERT INTO storm_snapshot_scores VALUES (:r, :s, :p, NULL)"),
                         {"r": run, "s": sid, "p": p})
        conn.execute(text(
            "INSERT INTO weather_observations (observed_at, latitude, longitude, "
            "precipitation_mm_h, precipitation_24h_mm, is_raining) "
            "VALUES ('2026-12-12T03:00Z', 32.37, 15.0, 12, 30, TRUE)"
        ))
        # road 0: a driver report; road 1: reported but an operator found it dry
        for sid in ids[:2]:
            conn.execute(text(
                "INSERT INTO flood_reports (segment_id, geom, severity_level, source_type, "
                "created_at) SELECT segment_id, ST_LineInterpolatePoint(geom, 0.5), 2, "
                "'crowd_report', '2026-12-12T04:00Z' FROM road_segments WHERE segment_id = :s"
            ), {"s": sid})
        conn.execute(text(
            "INSERT INTO ai_field_verifications (segment_id, actual_verified_state, verified_at) "
            "VALUES (:s, FALSE, '2026-12-12T06:00Z')"
        ), {"s": ids[1]})
        df = query_storm(conn, "t", START, END).set_index("segment_id")
    finally:
        trans.rollback()
        conn.close()
        engine.dispose()
    assert df.loc[ids, LABEL_COLUMN].tolist() == [1, 0, 0]
    assert df.loc[ids, "label_source"].tolist() == ["reported", "verified_dry", "unreported"]
    assert df.loc[ids[0], "model_forecast"] == 0.8
    assert not df.loc[ids[0], "known_spot"]  # its only report came during the storm
    assert lead_hours(df.reset_index()) == [10.0]
    assert df.loc[ids[0], "precipitation_24h_mm"] == 30
