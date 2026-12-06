import numpy as np

from floodml.data import synthetic_dataset
from floodml.export import export_model, load_model
from floodml.features import FEATURE_COLUMNS, build_features, profile_features

UNDERPASS_PROFILE = [
    {"dist_m": 0, "elevation_m": 14.9},
    {"dist_m": 100, "elevation_m": 9.2},
    {"dist_m": 200, "elevation_m": 14.7},
]


def test_profile_features_detects_sag():
    f = profile_features(UNDERPASS_PROFILE)
    assert f["sag_depth_m"] == 5.5
    assert f["max_grade_pct"] == 5.7


def test_profile_features_empty():
    assert profile_features(None) == {"sag_depth_m": 0.0, "max_grade_pct": 0.0}


def test_build_features_columns_and_no_nans():
    X = build_features(synthetic_dataset(200))
    assert list(X.columns) == FEATURE_COLUMNS
    assert not X.isna().any().any()


def test_train_export_roundtrip(tmp_path):
    import xgboost as xgb

    df = synthetic_dataset(600)
    X, y = build_features(df), df["actual_verified_state"].astype(int)
    model = xgb.XGBClassifier(n_estimators=20, max_depth=3).fit(X, y)
    path = export_model(model, tmp_path, {"rows": 600})
    loaded = load_model(path)
    np.testing.assert_allclose(loaded.predict_proba(X), model.predict_proba(X), rtol=1e-6)
