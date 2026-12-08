import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from floodml.data import sqlalchemy_sync_url, synthetic_dataset
from floodml.dataset import assemble
from floodml.export import export_model, load_model, meta_path_for
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN, build_features, feature_row
from floodml.predict import calibrate, predict_proba
from train_model import train

ROOT = Path(__file__).resolve().parent.parent

UNDERPASS = {
    "basin_risk_score": 94.5,
    "min_elevation": 9.2,
    "max_elevation": 14.9,
    "length_m": 200.0,
    "precipitation_1h_mm": 30.0,
    "precipitation_24h_mm": 90.0,
    "soil_moisture_m3m3": 0.42,
}


def test_feature_row_values():
    f = feature_row(UNDERPASS)
    assert list(f) == FEATURE_COLUMNS
    assert f["elevation_relief_m"] == pytest.approx(5.7)
    assert f["slope_pct"] == pytest.approx(2.85)
    assert f["rain_intensity_ratio"] == pytest.approx(1 / 3)


def test_feature_row_defaults_and_guards():
    f = feature_row(
        {"precipitation_1h_mm": 5.0, "precipitation_24h_mm": None, "min_elevation": float("nan")}
    )
    assert f["precipitation_24h_mm"] == 5.0  # never below the last hour
    assert f["min_elevation_m"] == 10.0 and f["soil_moisture_m3m3"] == 0.25
    assert f["rain_intensity_ratio"] == 1.0


def test_synthetic_follows_hydrology_rules():
    df = synthetic_dataset(6000)
    assert 0.03 < df[LABEL_COLUMN].mean() < 0.4  # floods are the minority class
    wet_basin = df[(df.basin_risk_score > 70) & (df.precipitation_1h_mm > 20)]
    dry_flat = df[(df.basin_risk_score < 20) & (df.precipitation_24h_mm < 2)]
    assert wet_basin[LABEL_COLUMN].mean() > 0.6
    assert dry_flat[LABEL_COLUMN].mean() < 0.02


def test_assemble_synthetic_only():
    df = assemble(None, bootstrap_synthetic=True, synthetic_rows=300)
    assert list(df.columns[: len(FEATURE_COLUMNS)]) == FEATURE_COLUMNS
    assert set(df.source) == {"synthetic"} and not df[FEATURE_COLUMNS].isna().any().any()


def test_assemble_needs_a_source():
    with pytest.raises(ValueError):
        assemble(None, bootstrap_synthetic=False)


def test_train_metrics_and_class_balance():
    model, meta = train(assemble(None, True, 5000))
    assert meta["scale_pos_weight"] > 1  # positives are rarer
    # Synthetic labels are drawn from probabilities, so perfect scores are impossible.
    # Depth-3, regularised trees trade a little precision at the raw 0.5 cut for robustness.
    assert meta["f1_score"] > 0.45 and meta["recall"] > 0.6 and meta["roc_auc"] > 0.9
    assert set(meta["feature_importances"]) == set(FEATURE_COLUMNS)
    risky = predict_proba(model, meta, build_features([UNDERPASS]))[0]
    dry = predict_proba(
        model,
        meta,
        build_features(
            [
                {
                    **UNDERPASS,
                    "precipitation_1h_mm": 0,
                    "precipitation_24h_mm": 0,
                    "soil_moisture_m3m3": 0.1,
                    "basin_risk_score": 5,
                }
            ]
        ),
    )[0]
    assert risky > 0.7 and dry < 0.02


def test_export_roundtrip(tmp_path):
    model, meta = train(assemble(None, True, 600))
    path = export_model(model, tmp_path, meta)
    loaded, meta2 = load_model(path)
    X = build_features(synthetic_dataset(50))
    np.testing.assert_allclose(loaded.predict_proba(X), model.predict_proba(X), rtol=1e-6)
    assert meta2["training_samples_count"] == 600 and "trained_at" in meta2


def test_load_refuses_other_feature_set(tmp_path):
    model, meta = train(assemble(None, True, 300))
    path = export_model(model, tmp_path, meta)
    m = json.loads(meta_path_for(path).read_text())
    m["feature_columns"] = ["something_else"]
    meta_path_for(path).write_text(json.dumps(m))
    with pytest.raises(ValueError):
        load_model(path)


def test_url_normalisation():
    assert sqlalchemy_sync_url("postgresql+asyncpg://u@h/db") == "postgresql+psycopg://u@h/db"
    assert sqlalchemy_sync_url("postgresql://u@h/db") == "postgresql+psycopg://u@h/db"


def test_cli_end_to_end(tmp_path):
    csv = tmp_path / "train.csv"
    subprocess.run(
        [
            sys.executable,
            "build_dataset.py",
            "--bootstrap-synthetic",
            "--no-db",
            "--synthetic-rows",
            "800",
            "--out",
            str(csv),
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    assert len(pd.read_csv(csv)) == 800
    out = subprocess.run(
        [sys.executable, "train_model.py", "--dataset", str(csv), "--out-dir", str(tmp_path)],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    result = json.loads(out.stdout.strip().splitlines()[-1])
    assert result["training_samples_count"] == 800
    assert (tmp_path / "flood_xgb_latest.json").exists()
    assert (tmp_path / "flood_xgb_latest.meta.json").exists()


def test_calibration_undoes_class_weighting():
    assert calibrate(np.array([0.5]), 1.0)[0] == pytest.approx(0.5)
    # Raw 0.5 under weight 9 means true odds 1:9.
    assert calibrate(np.array([0.5]), 9.0)[0] == pytest.approx(0.1)


def test_calibrated_probabilities_match_observed_rates():
    df = assemble(None, True, 8000)
    model, meta = train(df)
    p = predict_proba(model, meta, df[FEATURE_COLUMNS])
    assert p.mean() == pytest.approx(df[LABEL_COLUMN].mean(), abs=0.03)
