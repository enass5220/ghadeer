"""Storm snapshots for the research evaluation (migration 012).

After the model scores the road network, `snapshot` copies every segment's probability
into storm_snapshot_scores with the rain and model it used, so each storm can be scored
later against what people reported (ml-pipeline/evaluate_storms.py). Phases:
  'forecast': forecast_flood_probability, while rain is forecast (before a storm).
  'observed': ai_flood_probability, while it rains.
At most one run per phase per MIN_GAP_MINUTES keeps the log small on a free database.
"""

import json
import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from services import ml_predictor

log = logging.getLogger("floodguard.storm_log")

MIN_GAP_MINUTES = 55
_META_KEYS = ("trained_at", "training_samples_count", "real_samples_count", "feature_columns")
_COLUMN = {"forecast": "forecast_flood_probability", "observed": "ai_flood_probability"}


async def snapshot(session: AsyncSession, phase: str, rain: dict[str, Any]) -> int | None:
    """Log one run of `phase`; returns its run_id, or None if skipped.

    Runs in a savepoint: a failure here (e.g. migration 012 not applied yet) is logged and
    never undoes the scoring it records.
    """
    try:
        async with session.begin_nested():
            return await _snapshot(session, phase, rain)
    except SQLAlchemyError as exc:
        log.warning("Storm snapshot (%s) failed: %s", phase, exc)
        return None


async def _snapshot(session: AsyncSession, phase: str, rain: dict[str, Any]) -> int | None:
    column = _COLUMN[phase]
    recent = (
        await session.execute(
            text(
                "SELECT 1 FROM storm_snapshot_runs WHERE phase = :phase "
                "AND taken_at > NOW() - make_interval(mins => :gap) LIMIT 1"
            ),
            {"phase": phase, "gap": MIN_GAP_MINUTES},
        )
    ).first()
    if recent:
        return None
    meta = ml_predictor.get_predictor().meta
    run_id = (
        await session.execute(
            text(
                "INSERT INTO storm_snapshot_runs (phase, model_trained_at, model_meta, rain) "
                "VALUES (:phase, :trained_at, CAST(:meta AS jsonb), CAST(:rain AS jsonb)) "
                "RETURNING run_id"
            ),
            {
                "phase": phase,
                "trained_at": meta.get("trained_at"),
                "meta": json.dumps({k: meta.get(k) for k in _META_KEYS}),
                "rain": json.dumps(rain, default=str),
            },
        )
    ).scalar_one()
    peak = "forecast_peak_at" if phase == "forecast" else "NULL::timestamptz"
    count = (
        await session.execute(
            text(
                f"INSERT INTO storm_snapshot_scores (run_id, segment_id, probability, peak_at) "
                f"SELECT :run, segment_id, COALESCE({column}, 0), {peak} FROM road_segments"
            ),
            {"run": run_id},
        )
    ).rowcount
    await session.execute(
        text("UPDATE storm_snapshot_runs SET segments_count = :n WHERE run_id = :run"),
        {"n": count, "run": run_id},
    )
    log.info("Storm snapshot %s (%s): %s segments", run_id, phase, count)
    return run_id
