"""Train the FloodGuard XGBoost flood classifier and export it.

    python train_model.py --bootstrap-synthetic                        # out of the box
    python train_model.py --bootstrap-synthetic --database-url "$DATABASE_URL" --mark-trained
    python train_model.py --dataset data/training.csv                  # from build_dataset.py

Writes models/flood_xgb_latest.json and models/flood_xgb_latest.meta.json
(training_samples_count, trained_at, f1_score, precision, recall, feature importances).
Real verifications get --real-weight times the weight of a synthetic row.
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
from floodml.dataset import assemble
from floodml.export import MODEL_DIR, export_model
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN

log = logging.getLogger("floodml")


def train(
    df: pd.DataFrame, real_weight: float = 5.0, seed: int = 42
) -> tuple[xgb.XGBClassifier, dict]:
    X = df[FEATURE_COLUMNS].astype(float)
    y = df[LABEL_COLUMN].astype(int)
    w = np.where(df["source"] == "verified", real_weight, 1.0)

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
        n_estimators=300,
        max_depth=4,
        learning_rate=0.05,
        subsample=0.9,
        colsample_bytree=0.9,
        min_child_weight=2,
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
    meta = {
        "trained_at": datetime.now(UTC).isoformat(),
        "training_samples_count": int(len(df)),
        "real_samples_count": int((df["source"] == "verified").sum()),
        "synthetic_samples_count": int((df["source"] == "synthetic").sum()),
        "positive_rate": round(float(y.mean()), 4),
        "scale_pos_weight": scale_pos_weight,
        "decision_threshold_calibrated": round(1 / (1 + scale_pos_weight), 4),
        "real_weight": real_weight,
        **metrics,
        "feature_importances": dict(sorted(importances.items(), key=lambda kv: -kv[1])),
    }
    return model, meta


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    p.add_argument("--no-db", action="store_true", help="ignore DATABASE_URL")
    p.add_argument("--bootstrap-synthetic", action="store_true")
    p.add_argument("--synthetic-rows", type=int, default=5000)
    p.add_argument("--dataset", type=Path, help="CSV from build_dataset.py instead of querying")
    p.add_argument("--real-weight", type=float, default=5.0)
    p.add_argument("--mark-trained", action="store_true", help="stamp used verifications")
    p.add_argument("--out-dir", type=Path, default=MODEL_DIR)
    p.add_argument("--seed", type=int, default=42)
    a = p.parse_args()

    db = None if a.no_db else a.database_url
    df = (
        pd.read_csv(a.dataset)
        if a.dataset
        else assemble(db, a.bootstrap_synthetic, a.synthetic_rows)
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
