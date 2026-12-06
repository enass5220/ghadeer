"""Assemble the training table: real verifications and/or synthetic bootstrap rows."""

import logging

import pandas as pd

from floodml.data import load_verifications, synthetic_dataset
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN, build_features

log = logging.getLogger("floodml")


def assemble(
    database_url: str | None,
    bootstrap_synthetic: bool,
    synthetic_rows: int = 5000,
    seed: int = 7,
) -> pd.DataFrame:
    """Rows with FEATURE_COLUMNS, the label, `source` and (for real rows) `verification_id`."""
    frames = []
    if database_url:
        real = load_verifications(database_url)
        real["source"] = "verified"
        log.info("Loaded %d ground-truth verifications", len(real))
        frames.append(real)
    if bootstrap_synthetic:
        frames.append(synthetic_dataset(synthetic_rows, seed))
        log.info("Generated %d synthetic bootstrap rows", synthetic_rows)
    if not frames:
        raise ValueError("No data source: give a database URL and/or --bootstrap-synthetic")
    raw = pd.concat(frames, ignore_index=True)
    if raw.empty:
        raise ValueError("No training rows found")
    out = build_features(raw)
    out[LABEL_COLUMN] = raw[LABEL_COLUMN].astype(bool).to_numpy()
    out["source"] = raw["source"].to_numpy()
    out["verification_id"] = raw.get("verification_id", pd.Series([None] * len(raw))).to_numpy()
    return out[[*FEATURE_COLUMNS, LABEL_COLUMN, "source", "verification_id"]]
