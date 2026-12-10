"""Flood model inference and retraining for the backend.

- While it rains, `score_segments` runs the exported XGBoost model on every road segment
  (current rainfall + terrain features) and writes road_segments.ai_flood_probability.
  Roads whose terrain matches a road citizens or operators confirmed flooded are raised
  towards the hazard threshold in a comparable storm (floodml.similarity).
- `score_forecast` does the same for every wet hour of the next 24 hours of forecast rain
  and keeps each road's worst hour in road_segments.forecast_flood_probability, so risky
  roads show up before a storm starts, ready for a field check.
- `retrain` runs ml-pipeline/train_model.py on the collected ground-truth labels (plus the
  synthetic bootstrap) in a subprocess, then hot-reloads the new model in this process.

Features come from floodml.features, the same code the training pipeline uses
(install with `pip install -e ../ml-pipeline`).
"""

import asyncio
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from services.weather import RainForecast

log = logging.getLogger("floodguard.ml")

SEGMENT_FEATURES_SQL = """
SELECT segment_id, basin_risk_score::float AS basin_risk_score,
       min_elevation::float AS min_elevation, max_elevation::float AS max_elevation,
       length_m,
       is_underpass_or_ford, upstream_catchment_score::float AS upstream_catchment_score,
       distance_to_coast_km::float AS distance_to_coast_km, near_lowland_or_sabkha
FROM road_segments
"""


@dataclass
class RainInputs:
    precipitation_1h_mm: float
    precipitation_24h_mm: float | None
    soil_moisture_m3m3: float | None
    precipitation_3h_mm: float | None = None
    precipitation_72h_mm: float | None = None


class FloodPredictor:
    """Holds the loaded model; reload() swaps it atomically for hot reloads."""

    def __init__(self, model_path: Path):
        self.model_path = model_path
        self._model: Any = None
        self.meta: dict[str, Any] = {}
        self.error: str | None = None

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def reload(self) -> bool:
        try:
            from floodml.export import load_model

            model, meta = load_model(self.model_path)
        except FileNotFoundError:
            self.error = f"No model at {self.model_path}; run train_model.py or retrain"
            log.warning(self.error)
            return False
        except Exception as exc:  # noqa: BLE001 - keep serving with the previous model
            self.error = f"Model load failed: {exc}"
            log.exception("Model load failed")
            return False
        self._model, self.meta, self.error = model, meta, None
        log.info(
            "Loaded flood model trained %s on %s samples (F1 %s)",
            meta.get("trained_at"),
            meta.get("training_samples_count"),
            meta.get("f1_score"),
        )
        return True

    def predict(self, rows: list[dict[str, Any]]) -> list[float]:
        if self._model is None:
            raise RuntimeError(self.error or "model not loaded")
        from floodml.features import build_features
        from floodml.predict import flood_probability

        probs, _ = flood_probability(self._model, self.meta, build_features(rows))
        return [float(p) for p in probs]

    def predict_peak(
        self, segments: list[dict[str, Any]], hours: list[RainInputs]
    ) -> tuple[list[float], list[int | None]]:
        """Each segment's highest probability over `hours`, and the index of that hour.

        Terrain features are built once; only the rain columns change from hour to hour.
        """
        if self._model is None:
            raise RuntimeError(self.error or "model not loaded")
        import numpy as np
        from floodml.features import build_features, feature_row
        from floodml.predict import flood_probability

        best = np.zeros(len(segments))
        best_hour: list[int | None] = [None] * len(segments)
        if not segments or not hours:
            return best.tolist(), best_hour
        X = build_features(segments)
        for i, rain in enumerate(hours):
            rain_features = feature_row(_rain_row(rain))
            for col in RAIN_FEATURES:
                X[col] = rain_features[col]
            probs, _ = flood_probability(self._model, self.meta, X)
            better = np.asarray(probs) > best
            best = np.where(better, probs, best)
            for j in np.flatnonzero(better):
                best_hour[j] = i
        return [float(p) for p in best], best_hour

    def info(self) -> dict[str, Any]:
        keys = (
            "trained_at",
            "training_samples_count",
            "real_samples_count",
            "real_positive_count",
            "crowd_report_samples_count",
            "hard_negative_samples_count",
            "f1_score",
            "precision",
            "recall",
            "feature_importances",
        )
        return {
            "loaded": self.loaded,
            "model_path": str(self.model_path),
            "error": self.error,
            **{k: self.meta.get(k) for k in keys},
            "terrain_prototype_count": (self.meta.get("terrain_similarity") or {}).get(
                "prototype_count"
            ),
        }


# Features that depend only on the weather, not on the road (floodml.features).
RAIN_FEATURES = (
    "precipitation_1h_mm",
    "precipitation_3h_mm",
    "precipitation_24h_mm",
    "precipitation_72h_mm",
    "soil_moisture_m3m3",
    "rain_intensity_ratio",
)


def _rain_row(rain: RainInputs) -> dict[str, Any]:
    return {
        "precipitation_1h_mm": rain.precipitation_1h_mm,
        "precipitation_24h_mm": rain.precipitation_24h_mm,
        "precipitation_3h_mm": rain.precipitation_3h_mm,
        "precipitation_72h_mm": rain.precipitation_72h_mm,
        "soil_moisture_m3m3": rain.soil_moisture_m3m3,
    }


_predictor: FloodPredictor | None = None


def get_predictor() -> FloodPredictor:
    global _predictor
    if _predictor is None:
        _predictor = FloodPredictor(Path(get_settings().model_path))
        _predictor.reload()
    return _predictor


async def score_segments(session: AsyncSession, rain: RainInputs) -> int:
    """Update ai_flood_probability on every segment. Returns segments scored (0 if no model)."""
    predictor = get_predictor()
    if not predictor.loaded:
        return 0
    segments = (await session.execute(text(SEGMENT_FEATURES_SQL))).mappings().all()
    if not segments:
        return 0
    rows = [
        {
            **s,
            "precipitation_1h_mm": rain.precipitation_1h_mm,
            "precipitation_24h_mm": rain.precipitation_24h_mm,
            "precipitation_3h_mm": rain.precipitation_3h_mm,
            "precipitation_72h_mm": rain.precipitation_72h_mm,
            "soil_moisture_m3m3": rain.soil_moisture_m3m3,
        }
        for s in segments
    ]
    probs = await asyncio.to_thread(predictor.predict, rows)
    await session.execute(
        text("UPDATE road_segments SET ai_flood_probability = :p WHERE segment_id = :id"),
        [
            {"id": s["segment_id"], "p": round(min(max(p, 0.0), 0.999), 3)}
            for s, p in zip(segments, probs, strict=True)
        ],
    )
    return len(segments)


async def score_forecast(session: AsyncSession, forecast: RainForecast) -> int:
    """Set every segment's forecast_flood_probability to its worst forecast hour.

    Only wet hours (rain in the 3 hours up to them) are scored: a dry hour cannot flood a
    road. With no rain forecast (a dry day) the model is not run: roads not already at 0
    are reset to 0 and the rest are left as they are, so dry runs after the first touch
    no rows. Returns segments changed or scored (0 if no model loaded, in which case the
    previous forecast scores are left untouched).
    """
    predictor = get_predictor()
    if not predictor.loaded:
        return 0
    wet = forecast.wet_hours
    if not wet:
        result = await session.execute(
            text(
                "UPDATE road_segments SET forecast_flood_probability = 0, forecast_peak_at = NULL "
                "WHERE forecast_flood_probability <> 0 OR forecast_peak_at IS NOT NULL"
            )
        )
        return result.rowcount or 0
    segments = (await session.execute(text(SEGMENT_FEATURES_SQL))).mappings().all()
    if not segments:
        return 0
    hours = [
        RainInputs(
            precipitation_1h_mm=h.precipitation_1h_mm,
            precipitation_24h_mm=h.precipitation_24h_mm,
            precipitation_3h_mm=h.precipitation_3h_mm,
            precipitation_72h_mm=h.precipitation_72h_mm,
            soil_moisture_m3m3=h.soil_moisture_m3m3,
        )
        for h in wet
    ]
    probs, peak_idx = await asyncio.to_thread(
        predictor.predict_peak, [dict(s) for s in segments], hours
    )
    await session.execute(
        text(
            "UPDATE road_segments SET forecast_flood_probability = :p, forecast_peak_at = :at "
            "WHERE segment_id = :id"
        ),
        [
            {
                "id": s["segment_id"],
                "p": round(min(max(p, 0.0), 0.999), 3),
                "at": wet[i].at if i is not None else None,
            }
            for s, p, i in zip(segments, probs, peak_idx, strict=True)
        ],
    )
    return len(segments)


# ---------------------------------------------------------------- persistence
# Hosts with an ephemeral disk lose a retrained model on restart, so every retrained
# model is also stored in the ml_models table and restored at startup.

KEEP_MODELS = 5
# Set when the newest stored model predates a feature change: retrain without waiting for
# new field checks, so the real labels are learned again with the new features.
stored_model_outdated = False


async def save_model_to_db(session: AsyncSession) -> int:
    """Store the current model files as the newest ml_models row; returns its id."""
    from floodml.export import meta_path_for

    path = Path(get_settings().model_path)
    model_id = (
        await session.execute(
            text(
                "INSERT INTO ml_models (model_json, meta) VALUES (:m, CAST(:meta AS jsonb)) "
                "RETURNING model_id"
            ),
            {"m": path.read_text(), "meta": meta_path_for(path).read_text()},
        )
    ).scalar_one()
    await session.execute(
        text(
            "DELETE FROM ml_models WHERE model_id NOT IN "
            "(SELECT model_id FROM ml_models ORDER BY created_at DESC LIMIT :keep)"
        ),
        {"keep": KEEP_MODELS},
    )
    return model_id


async def restore_model_from_db(session: AsyncSession) -> bool:
    """Load the newest stored model if it is newer than the one on disk. True if restored."""
    from floodml.export import meta_path_for

    row = (
        await session.execute(
            text("SELECT model_json, meta FROM ml_models ORDER BY created_at DESC LIMIT 1")
        )
    ).one_or_none()
    if row is None:
        return False
    from floodml.features import FEATURE_COLUMNS

    if row.meta.get("feature_columns") != FEATURE_COLUMNS:
        # Trained before a feature change (e.g. the 72h rain total): keep the baked model,
        # and let the scheduler retrain on the real labels at the next dry moment.
        global stored_model_outdated
        stored_model_outdated = True
        log.warning("Stored model uses another feature set; it will be retrained")
        return False
    predictor = get_predictor()
    stored_at = str(row.meta.get("trained_at") or "")
    if predictor.loaded and stored_at <= str(predictor.meta.get("trained_at") or ""):
        return False
    path = Path(predictor.model_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".restore.tmp")
    tmp.write_text(row.model_json)
    os.replace(tmp, path)
    meta_path_for(path).write_text(json.dumps(row.meta))
    restored = predictor.reload()
    if restored:
        log.info("Restored flood model trained %s from the database", stored_at)
    return restored


class RetrainError(RuntimeError):
    pass


_retrain_lock = asyncio.Lock()


def retrain_in_progress() -> bool:
    return _retrain_lock.locked()


async def retrain() -> tuple[dict[str, Any], str]:
    """Run train_model.py (synthetic bootstrap + verified labels), then hot-reload.

    Returns (model info, last lines of the training log). Raises RetrainError on failure;
    the previously loaded model keeps serving in that case.
    """
    s = get_settings()
    if _retrain_lock.locked():
        raise RetrainError("A retraining run is already in progress")
    async with _retrain_lock:
        env = {
            **os.environ,
            # Passed via the environment, not argv, so it never shows in process listings.
            "DATABASE_URL": s.database_url,
        }
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "train_model.py",
            "--bootstrap-synthetic",
            "--mark-trained",
            "--out-dir",
            str(Path(s.model_path).parent),
            cwd=str(s.ml_pipeline_dir),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), s.retrain_timeout_seconds)
        except TimeoutError as exc:
            proc.kill()
            await proc.wait()
            raise RetrainError("Training timed out") from exc
        log_text = out.decode(errors="replace")
        tail = "\n".join(log_text.strip().splitlines()[-15:])
        if proc.returncode != 0:
            raise RetrainError(f"Training failed (exit {proc.returncode}):\n{tail}")
        predictor = get_predictor()
        if not predictor.reload():
            raise RetrainError(predictor.error or "Model reload failed")
        return predictor.info(), tail
