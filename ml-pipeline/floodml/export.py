"""Model export: XGBoost native JSON (portable, no pickle) plus a metadata sidecar."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import xgboost as xgb

from floodml.features import FEATURE_COLUMNS


def export_model(model: xgb.XGBClassifier, out_dir: Path, metrics: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / "flood_model.json"
    model.save_model(model_path)
    meta = {
        "feature_columns": FEATURE_COLUMNS,
        "trained_at": datetime.now(UTC).isoformat(),
        "xgboost_version": xgb.__version__,
        "metrics": metrics,
    }
    (out_dir / "flood_model.meta.json").write_text(json.dumps(meta, indent=2))
    return model_path


def load_model(model_path: Path) -> xgb.XGBClassifier:
    """Load an exported model; the backend uses this for inference."""
    meta = json.loads(model_path.with_suffix(".meta.json").read_text())
    if meta["feature_columns"] != FEATURE_COLUMNS:
        raise ValueError("Model was trained with a different feature set; retrain it.")
    model = xgb.XGBClassifier()
    model.load_model(model_path)
    return model
