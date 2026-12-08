"""Calibrated flood probabilities from an exported model.

Training weights positives by scale_pos_weight (w) to counter class imbalance, which
inflates raw scores: the model learns odds w times too high. Dividing the odds by w
recovers the probability under the real class balance:

    p = s / (s + (1 - s) * w)

Both the backend and evaluation code use this, so ai_flood_probability means
"chance this road is flooded", and the 0.70 hazard threshold keeps its meaning.
"""

from typing import Any

import numpy as np


def calibrate(raw: np.ndarray, scale_pos_weight: float) -> np.ndarray:
    raw = np.clip(np.asarray(raw, dtype=float), 1e-9, 1 - 1e-9)
    return raw / (raw + (1 - raw) * scale_pos_weight)


def predict_proba(model: Any, meta: dict[str, Any], X) -> np.ndarray:
    raw = model.predict_proba(X)[:, 1]
    return calibrate(raw, float(meta.get("scale_pos_weight") or 1.0))


def flood_probability(model: Any, meta: dict[str, Any], X) -> tuple[np.ndarray, np.ndarray]:
    """(probability, terrain similarity): the calibrated model probability, raised for roads
    whose terrain matches a confirmed Misrata flood while it rains (floodml.similarity)."""
    from floodml.similarity import blend

    return blend(predict_proba(model, meta, X), meta.get("terrain_similarity"), X)
