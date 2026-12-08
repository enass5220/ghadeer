"""Train the FloodGuard XGBoost flood classifier and export it.

    python train_model.py --bootstrap-synthetic                        # out of the box
    python train_model.py --bootstrap-synthetic --database-url "$DATABASE_URL" --mark-trained
    python train_model.py --dataset data/training.csv                  # from build_dataset.py

Writes models/flood_xgb_latest.json and models/flood_xgb_latest.meta.json
(training_samples_count, trained_at, f1_score, precision, recall, feature importances, and
the terrain-similarity profile of confirmed Misrata floods: floodml/similarity.py).

Real Misrata rows (verifications, crowd reports, hard negatives) weigh --real-weight (5.0)
against 1.0 for a synthetic row. The trees are kept shallow and regularised because the
real data is tiny (tens of rows): depth 3, at least 2 weighted samples per leaf, L2 = 2.0,
80% row and column subsampling.
"""

import argparse
import json
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.metrics import f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split

from floodml.data import mark_trained
from floodml.dataset import REAL_WEIGHT, assemble
from floodml.export import MODEL_DIR, export_model
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN
from floodml.similarity import fit_terrain_profile, terrain_similarity
from floodml.weather_history import backfill

log = logging.getLogger("floodml")

# Conservative settings for a model whose real data is a few dozen rows.
XGB_PARAMS = {
    "n_estimators": 300,
    "learning_rate": 0.05,
    "max_depth": 3,
    "min_child_weight": 2,
    "reg_lambda": 2.0,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
}


def sample_weights(df: pd.DataFrame, real_weight: float = REAL_WEIGHT) -> np.ndarray:
    """The dataset's sample_weight column; older CSVs without it weigh real rows by source."""
    if "sample_weight" in df and df["sample_weight"].notna().all():
        return df["sample_weight"].astype(float).to_numpy()
    return np.where(df["source"] == "synthetic", 1.0, real_weight)


def train(
    df: pd.DataFrame, real_weight: float = 5.0, seed: int = 42
) -> tuple[xgb.XGBClassifier, dict]:
    X = df[FEATURE_COLUMNS].astype(float)
    y = df[LABEL_COLUMN].astype(int)
    w = sample_weights(df, real_weight)

    counts = y.value_counts()
    can_evaluate = len(counts) == 2 and counts.min() >= 2 and len(df) >= 10
    if can_evaluate:
        X_tr, X_te, y_tr, y_te, w_tr, _ = train_test_split(
            X, y, w, test_size=0.2, random_state=seed, stratify=y
        )
    else:
        log.warning("Too few rows of each class for a held-out test set; training on all rows")
        X_tr, y_tr, w_tr, X_te, y_te = X, y, w, None, None

    # Floods are rarer than dry conditions: weight positives up to balance the classes.
    pos, neg = int(y_tr.sum()), int(len(y_tr) - y_tr.sum())
    scale_pos_weight = neg / pos if pos else 1.0

    model = xgb.XGBClassifier(
        **XGB_PARAMS,
        scale_pos_weight=scale_pos_weight,
        eval_metric="aucpr",
        random_state=seed,
    )
    model.fit(X_tr, y_tr, sample_weight=w_tr)

    metrics: dict = {"precision": None, "recall": None, "f1_score": None, "roc_auc": None}
    if X_te is not None:
        # Decisions use the balanced classifier (raw score >= 0.5), which favours recall on
        # the rare flood class. Exported probabilities are calibrated (floodml.predict).
        proba = model.predict_proba(X_te)[:, 1]
        pred = (proba >= 0.5).astype(int)
        metrics = {
            "precision": round(float(precision_score(y_te, pred, zero_division=0)), 4),
            "recall": round(float(recall_score(y_te, pred, zero_division=0)), 4),
            "f1_score": round(float(f1_score(y_te, pred, zero_division=0)), 4),
            "roc_auc": round(float(roc_auc_score(y_te, proba)), 4),
            "test_samples_count": int(len(y_te)),
        }
    gain = model.get_booster().get_score(importance_type="gain")
    total = sum(gain.values()) or 1.0
    importances = {c: round(gain.get(c, 0.0) / total, 4) for c in FEATURE_COLUMNS}
    profile = fit_terrain_profile(df)
    real = df["source"] != "synthetic"
    sources = df["source"].value_counts()
    meta = {
        "trained_at": datetime.now(UTC).isoformat(),
        "training_samples_count": int(len(df)),
        "real_samples_count": int(real.sum()),
        "real_positive_count": int((real & y.astype(bool)).sum()),
        "verified_samples_count": int(sources.get("verified", 0)),
        "crowd_report_samples_count": int(sources.get("crowd_report", 0)),
        "hard_negative_samples_count": int(sources.get("hard_negative", 0)),
        "synthetic_samples_count": int(sources.get("synthetic", 0)),
        "positive_rate": round(float(y.mean()), 4),
        "scale_pos_weight": scale_pos_weight,
        "decision_threshold_calibrated": round(1 / (1 + scale_pos_weight), 4),
        "real_weight": real_weight,
        "xgb_params": XGB_PARAMS,
        **metrics,
        "terrain_similarity": profile,
        **_similarity_check(df, profile),
        "feature_importances": dict(sorted(importances.items(), key=lambda kv: -kv[1])),
    }
    return model, meta


def _similarity_check(df: pd.DataFrame, profile: dict | None) -> dict:
    """How many sampled unflooded roads look like a flooded one: terrain twins the model will
    flag in a comparable storm. A high share means the terrain features cannot tell the
    reported roads apart from the rest of the network."""
    if not profile:
        return {}
    neg = df[df["source"] == "hard_negative"]
    if neg.empty:
        return {}
    sim = terrain_similarity(profile, neg)
    flag_from = 0.70 / profile["alpha"]
    return {
        "hard_negatives_terrain_twins": int((sim >= flag_from).sum()),
        "hard_negatives_mean_similarity": round(float(sim.mean()), 4),
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    p.add_argument("--no-db", action="store_true", help="ignore DATABASE_URL")
    p.add_argument("--bootstrap-synthetic", action="store_true")
    p.add_argument("--synthetic-rows", type=int, default=5000)
    p.add_argument("--dataset", type=Path, help="CSV from build_dataset.py instead of querying")
    p.add_argument("--real-weight", type=float, default=REAL_WEIGHT)
    p.add_argument(
        "--min-confidence",
        type=float,
        default=60.0,
        help="crowd reports: least vote-based confidence (0-100) to count",
    )
    p.add_argument("--negatives-per-positive", type=int, default=4)
    p.add_argument(
        "--no-weather-backfill",
        action="store_true",
        help="skip Open-Meteo history; use stored weather polls only",
    )
    p.add_argument("--mark-trained", action="store_true", help="stamp used verifications")
    p.add_argument("--out-dir", type=Path, default=MODEL_DIR)
    p.add_argument("--seed", type=int, default=42)
    a = p.parse_args()

    db = None if a.no_db else a.database_url
    df = (
        pd.read_csv(a.dataset)
        if a.dataset
        else assemble(
            db,
            a.bootstrap_synthetic,
            a.synthetic_rows,
            min_confidence=a.min_confidence,
            negatives_per_positive=a.negatives_per_positive,
            real_weight=a.real_weight,
            fetch_weather=None if a.no_weather_backfill else backfill,
        )
    )
    model, meta = train(df, a.real_weight, a.seed)
    path = export_model(model, a.out_dir, meta)

    log.info(
        "Precision %s  Recall %s  F1 %s  ROC-AUC %s",
        meta["precision"],
        meta["recall"],
        meta["f1_score"],
        meta["roc_auc"],
    )
    log.info("Feature importances (gain share):")
    for name, share in meta["feature_importances"].items():
        log.info("  %-22s %.3f", name, share)
    prof = meta["terrain_similarity"]
    if prof:
        log.info(
            "Terrain similarity: %d flooded road profiles, reference storm %.1f mm in 3h; "
            "%s of %d sampled unflooded roads are terrain twins",
            prof["prototype_count"],
            prof["storm_precipitation_3h_mm"],
            meta.get("hard_negatives_terrain_twins", 0),
            meta["hard_negative_samples_count"],
        )
    else:
        log.info("Terrain similarity: off (no real flooded rows yet)")
    if a.mark_trained and db and not a.dataset:
        ids = [v for v in df.loc[df["source"] == "verified", "verification_id"] if v]
        log.info("Marked %d verifications as trained", mark_trained(db, ids))
    log.info("Saved %s", path)
    print(
        json.dumps(
            {
                "model_path": str(path),
                **{k: meta[k] for k in ("training_samples_count", "trained_at", "f1_score")},
            }
        )
    )


if __name__ == "__main__":
    main()
