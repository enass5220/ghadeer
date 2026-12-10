"""Storm-by-storm evaluation of the flood model against simple baselines.

    # 1. Freeze one storm into a CSV (read-only on the database):
    python evaluate_storms.py export --name storm-2026-12-12 \
        --start 2026-12-12T00:00Z --end 2026-12-14T00:00Z --out storms/
    # 2. Score every frozen storm, one by one and pooled:
    python evaluate_storms.py score storms/*.csv --json results.json
    # 3. Leave-one-storm-out retraining ablations (crowd labels, coastal/sabkha features):
    python evaluate_storms.py ablate --train data/training.csv storms/*.csv

One row per road segment per storm. Label 1 = a person reported water on it during the
storm (driver report, Mawasim report, or an operator's "flooded" check), unless an operator
checked it dry; label 0 otherwise (label_source says whether "checked dry" or "unreported").
Scores compared (docs/research/RESEARCH_PLAN.md):
  model_forecast  the model's highest forecast probability in the 24 h before the storm
  model_observed  the model's highest live probability during the storm
  rain_only       the storm's peak 24 h rain, the same for every road (storm-level skill)
  elevation_only  minus the segment's lowest elevation (lower = riskier)
  basin_only      the topographic sink score
  known_spot      1 if a person had reported or confirmed water there before (persistence)
The model scores come from storm_snapshot_runs (migration 012), which are logged live, so the
model never saw the storm it is scored on, as long as it was trained before the storm.
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

from floodml.data import _SEGMENT_TERRAIN, sqlalchemy_sync_url
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN, build_features

log = logging.getLogger("floodml.evaluate")

SCORES = ["model_forecast", "model_observed", "rain_only", "elevation_only", "basin_only",
          "known_spot"]
PROBABILITY_SCORES = {"model_forecast", "model_observed"}
SNAP_M = 50.0  # a report counts for a road within this distance
LINGER_HOURS = 72  # reports this long after the storm still count: water stays for days
TOP_SHARE = 0.05  # recall within the top 5% of roads: what a field team could check

EXPORT_SQL = f"""
WITH win AS (SELECT CAST(:start AS timestamptz) AS t0, CAST(:end AS timestamptz) AS t1),
rain AS (
    SELECT MAX(precipitation_mm_h)::float AS precipitation_1h_mm,
           MAX(precipitation_3h_mm)::float AS precipitation_3h_mm,
           MAX(precipitation_24h_mm)::float AS precipitation_24h_mm,
           MAX(precipitation_72h_mm)::float AS precipitation_72h_mm,
           AVG(soil_moisture_m3m3)::float AS soil_moisture_m3m3
    FROM weather_observations, win WHERE observed_at BETWEEN t0 AND t1
)
SELECT s.segment_id, {_SEGMENT_TERRAIN},
       rain.*,
       fc.p AS model_forecast, fc.first_alert_at, fc.trained_at AS forecast_model_trained_at,
       ob.p AS model_observed, ob.trained_at AS observed_model_trained_at,
       -- flooded before: report times, not known_flood_spots.created_at, which is the
       -- import time for backfilled Mawasim reports
       (EXISTS (SELECT 1 FROM flood_reports f
                WHERE f.source_type IN ('crowd_report', 'external_feed')
                  AND f.created_at < win.t0
                  AND (f.segment_id = s.segment_id
                       OR ST_DWithin(f.geom::geography, s.geom::geography, :snap_m)))
        OR EXISTS (SELECT 1 FROM ai_field_verifications v
                   WHERE v.segment_id = s.segment_id AND v.actual_verified_state
                     AND v.verified_at < win.t0)) AS known_spot,
       rep.first_report_at, rep.sources AS report_sources,
       ver.flooded AS verified_flooded, ver.dry AS verified_dry
FROM road_segments s CROSS JOIN rain CROSS JOIN win
LEFT JOIN LATERAL (
    SELECT MAX(sc.probability)::float AS p, MAX(r.model_trained_at) AS trained_at,
           MIN(r.taken_at) FILTER (WHERE sc.probability >= :threshold) AS first_alert_at
    FROM storm_snapshot_runs r JOIN storm_snapshot_scores sc USING (run_id)
    WHERE r.phase = 'forecast' AND sc.segment_id = s.segment_id
      AND r.taken_at BETWEEN win.t0 - interval '24 hours' AND win.t0
) fc ON TRUE
LEFT JOIN LATERAL (
    SELECT MAX(sc.probability)::float AS p, MAX(r.model_trained_at) AS trained_at
    FROM storm_snapshot_runs r JOIN storm_snapshot_scores sc USING (run_id)
    WHERE r.phase = 'observed' AND sc.segment_id = s.segment_id
      AND r.taken_at BETWEEN win.t0 AND win.t1
) ob ON TRUE
LEFT JOIN LATERAL (
    SELECT MIN(f.created_at) AS first_report_at,
           string_agg(DISTINCT f.source_type, ',') AS sources
    FROM flood_reports f
    WHERE (f.source_type = 'crowd_report'
           OR (f.source_type = 'external_feed' AND f.external_kind IS DISTINCT FROM 'drain'))
      AND f.created_at BETWEEN win.t0 AND win.t1 + make_interval(hours => :linger)
      AND (f.segment_id = s.segment_id
           OR ST_DWithin(f.geom::geography, s.geom::geography, :snap_m))
) rep ON TRUE
LEFT JOIN LATERAL (
    SELECT bool_or(v.actual_verified_state) AS flooded,
           bool_or(NOT v.actual_verified_state) AS dry
    FROM ai_field_verifications v
    WHERE v.segment_id = s.segment_id
      AND v.verified_at BETWEEN win.t0 AND win.t1 + make_interval(hours => :linger)
) ver ON TRUE
ORDER BY s.segment_id
"""


# --------------------------------------------------------------------------- labels


def label_storm(df: pd.DataFrame) -> pd.DataFrame:
    """Add LABEL_COLUMN and label_source. An operator's check overrides crowd reports."""
    df = df.copy()
    flooded = df["verified_flooded"].fillna(False).astype(bool)
    dry = df["verified_dry"].fillna(False).astype(bool) & ~flooded
    reported = df["first_report_at"].notna() & ~dry
    df[LABEL_COLUMN] = (flooded | reported).astype(int)
    df["label_source"] = np.select(
        [flooded, dry, reported], ["verified_flooded", "verified_dry", "reported"], "unreported"
    )
    return df


def add_baselines(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["rain_only"] = df["precipitation_24h_mm"].fillna(0.0)
    df["elevation_only"] = -df["min_elevation"].astype(float)
    df["basin_only"] = df["basin_risk_score"].fillna(0.0)
    df["known_spot"] = df["known_spot"].fillna(False).astype(float)
    return df


# --------------------------------------------------------------------------- metrics


def metrics(y: np.ndarray, score: np.ndarray, threshold: float | None = None) -> dict:
    """Ranking metrics for any score; thresholded ones only when `threshold` is given."""
    y = np.asarray(y, dtype=int)
    score = np.nan_to_num(np.asarray(score, dtype=float), nan=0.0)
    n, pos = len(y), int(y.sum())
    out: dict = {"n": n, "positives": pos, "roc_auc": None, "pr_auc": None}
    if 0 < pos < n:  # undefined when a storm has a single class
        out["roc_auc"] = round(float(roc_auc_score(y, score)), 4)
        out["pr_auc"] = round(float(average_precision_score(y, score)), 4)
    if pos:
        # ties are broken by position, so a constant score earns only its base rate
        order = np.argsort(-score, kind="stable")
        out["r_precision"] = round(float(y[order[:pos]].mean()), 4)
        top = max(1, int(np.ceil(TOP_SHARE * n)))
        out[f"recall_top_{int(TOP_SHARE * 100)}pct"] = round(float(y[order[:top]].sum() / pos), 4)
    if threshold is not None:
        pred = score >= threshold
        tp = int((pred & (y == 1)).sum())
        precision = tp / pred.sum() if pred.sum() else 0.0
        recall = tp / pos if pos else 0.0
        out.update(
            precision=round(precision, 4),
            recall=round(recall, 4),
            f1=round(2 * precision * recall / (precision + recall), 4) if tp else 0.0,
            brier=round(float(brier_score_loss(y, np.clip(score, 0, 1))), 4),
        )
    return out


def lead_hours(df: pd.DataFrame) -> list[float]:
    """Hours between the first forecast alert and the first report, for warned floods."""
    hit = df[(df[LABEL_COLUMN] == 1) & df["first_alert_at"].notna() & df["first_report_at"].notna()]
    lead = (pd.to_datetime(hit["first_report_at"], utc=True)
            - pd.to_datetime(hit["first_alert_at"], utc=True)).dt.total_seconds() / 3600
    return [round(float(h), 2) for h in lead if h >= 0]


def score_storm(df: pd.DataFrame, threshold: float) -> dict:
    df = add_baselines(df)
    y = df[LABEL_COLUMN].to_numpy()
    result = {
        s: metrics(y, df[s].to_numpy(), threshold if s in PROBABILITY_SCORES else None)
        for s in SCORES
        if s in df and df[s].notna().any()
    }
    leads = lead_hours(df)
    result["lead_hours"] = {"warned_floods": len(leads),
                            "median": float(np.median(leads)) if leads else None}
    return result


def leaked(df: pd.DataFrame) -> bool:
    """True if a model scored on this storm was trained after the storm began."""
    start = pd.to_datetime(df["storm_start"].iloc[0], utc=True)
    cols = [c for c in ("forecast_model_trained_at", "observed_model_trained_at") if c in df]
    return any((pd.to_datetime(df[c], utc=True, errors="coerce") > start).any() for c in cols)


# --------------------------------------------------------------------------- ablations


def _no_coastal(X: pd.DataFrame) -> pd.DataFrame:
    return X.assign(distance_to_coast_km=10.0, near_lowland_or_sabkha=0.0)


# name -> (training rows kept, feature transform applied to train and test)
ABLATIONS = {
    "full": (lambda d: d, lambda X: X),
    "no_crowd_labels": (lambda d: d[~d["source"].isin(["crowd_report", "known_spot"])],
                        lambda X: X),
    "no_coastal_sabkha": (lambda d: d, _no_coastal),
}


def ablate(train_df: pd.DataFrame, storms: list[pd.DataFrame], seed: int = 42) -> dict:
    """Leave one storm out: retrain on rows outside each storm's window, test on it."""
    from train_model import train  # the production training recipe

    out: dict = {}
    event_at = pd.to_datetime(train_df["event_at"], utc=True, errors="coerce")
    for storm in storms:
        name = storm["storm_name"].iloc[0]
        t0 = pd.to_datetime(storm["storm_start"].iloc[0], utc=True) - pd.Timedelta(hours=24)
        t1 = pd.to_datetime(storm["storm_end"].iloc[0], utc=True) + pd.Timedelta(hours=LINGER_HOURS)
        outside = train_df[event_at.isna() | (event_at < t0) | (event_at > t1)]
        X_test = build_features(storm)
        out[name] = {}
        for variant, (keep, transform) in ABLATIONS.items():
            rows = keep(outside).copy()
            rows[FEATURE_COLUMNS] = transform(rows[FEATURE_COLUMNS].astype(float))
            model, _ = train(rows, seed=seed)
            proba = model.predict_proba(transform(X_test))[:, 1]
            out[name][variant] = metrics(storm[LABEL_COLUMN].to_numpy(), proba)
    return out


# --------------------------------------------------------------------------- CLI


def query_storm(conn, name: str, start: str, end: str, threshold: float = 0.5) -> pd.DataFrame:
    """One labelled row per road segment for the storm [start, end]. Read-only."""
    from sqlalchemy import text

    df = pd.read_sql(text(EXPORT_SQL), conn, params={
        "start": start, "end": end, "snap_m": SNAP_M, "linger": LINGER_HOURS,
        "threshold": threshold,
    })
    return label_storm(df).assign(storm_name=name, storm_start=start, storm_end=end)


def export(database_url: str, name: str, start: str, end: str, threshold: float) -> pd.DataFrame:
    from sqlalchemy import create_engine

    engine = create_engine(sqlalchemy_sync_url(database_url))
    try:
        with engine.connect() as conn:
            return query_storm(conn, name, start, end, threshold)
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="freeze one storm from the database into a CSV")
    e.add_argument("--name", required=True)
    e.add_argument("--start", required=True, help="ISO time the rain began, e.g. 2026-12-12T00:00Z")
    e.add_argument("--end", required=True, help="ISO time the rain stopped")
    e.add_argument("--out", default="storms", help="folder for <name>.csv")
    e.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    e.add_argument("--threshold", type=float, default=0.5)
    s = sub.add_parser("score", help="metrics per storm and pooled, against the baselines")
    s.add_argument("storms", nargs="+")
    s.add_argument("--threshold", type=float, default=0.5)
    s.add_argument("--json", help="also write the results here")
    a = sub.add_parser("ablate", help="leave-one-storm-out retraining ablations")
    a.add_argument("storms", nargs="+")
    a.add_argument("--train", required=True, help="training CSV from build_dataset.py")
    a.add_argument("--json", help="also write the results here")
    args = p.parse_args(argv)

    if args.cmd == "export":
        if not args.database_url:
            p.error("--database-url or DATABASE_URL is required")
        df = export(args.database_url, args.name, args.start, args.end, args.threshold)
        Path(args.out).mkdir(parents=True, exist_ok=True)
        path = Path(args.out) / f"{args.name}.csv"
        df.to_csv(path, index=False)
        log.info("Wrote %s: %d roads, %d flooded", path, len(df), int(df[LABEL_COLUMN].sum()))
        return 0

    storms = [pd.read_csv(f) for f in args.storms]
    if args.cmd == "score":
        results = {}
        for df in storms:
            name = df["storm_name"].iloc[0]
            if leaked(df):
                log.warning("%s: the model was trained after the storm began; not held out", name)
            results[name] = score_storm(df, args.threshold)
        if len(storms) > 1:
            results["pooled"] = score_storm(pd.concat(storms, ignore_index=True), args.threshold)
    else:
        results = ablate(pd.read_csv(args.train), storms)
    text_out = json.dumps(results, indent=2)
    print(text_out)
    if args.json:
        Path(args.json).write_text(text_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
