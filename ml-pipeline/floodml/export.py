"""Model export: XGBoost native JSON (portable, no pickle) plus a metadata sidecar."""

import json
import os
import tempfile
from pathlib import Path
from typing import Any

import xgboost as xgb

from floodml.features import FEATURE_COLUMNS

MODEL_DIR = Path(__file__).resolve().parent.parent / "models"
MODEL_FILENAME = "flood_xgb_latest.json"
META_FILENAME = "flood_xgb_latest.meta.json"


def meta_path_for(model_path: Path) -> Path:
    return model_path.with_name(model_path.name.replace(".json", ".meta.json"))


def _atomic_write(path: Path, write) -> None:
    """Write to a temp file then rename, so a running server never reads half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=path.suffix)
    os.close(fd)
    try:
        write(tmp)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def export_model(model: xgb.XGBClassifier, out_dir: Path, meta: dict[str, Any]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / MODEL_FILENAME
    meta = {"feature_columns": FEATURE_COLUMNS, "xgboost_version": xgb.__version__, **meta}
    # Model first, metadata last: the metadata's arrival marks a complete export.
    _atomic_write(model_path, lambda p: model.save_model(p))
    _atomic_write(
        meta_path_for(model_path), lambda p: Path(p).write_text(json.dumps(meta, indent=2))
    )
    return model_path


def load_model(model_path: Path) -> tuple[xgb.XGBClassifier, dict[str, Any]]:
    """Load an exported model and its metadata; refuses a model built on other features."""
    meta = json.loads(meta_path_for(model_path).read_text())
    if meta.get("feature_columns") != FEATURE_COLUMNS:
        raise ValueError("Model was trained with a different feature set; retrain it.")
    model = xgb.XGBClassifier()
    model.load_model(model_path)
    return model, meta
