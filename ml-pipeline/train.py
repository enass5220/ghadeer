"""Train the FloodGuard XGBoost flood model.

    python train.py --source synthetic              # bootstrap model, no database needed
    python train.py --source db --database-url ...  # from ai_field_verifications
    python train.py --source both --database-url ...  # synthetic prior + real labels

Writes artifacts/flood_model.json and artifacts/flood_model.meta.json.
"""

import argparse
import os
from pathlib import Path

import pandas as pd
import xgboost as xgb
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split

from floodml.data import load_verifications, synthetic_dataset
from floodml.export import export_model
from floodml.features import LABEL_COLUMN, build_features

MIN_REAL_ROWS_FOR_DB_ONLY = 200


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--source", choices=["synthetic", "db", "both"], default="synthetic")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    parser.add_argument("--out", type=Path, default=Path(__file__).parent / "artifacts")
    parser.add_argument("--rows", type=int, default=4000, help="synthetic rows")
    args = parser.parse_args()

    frames = []
    if args.source in ("synthetic", "both"):
        frames.append(synthetic_dataset(args.rows))
    if args.source in ("db", "both"):
        if not args.database_url:
            parser.error("--database-url or DATABASE_URL is required for --source db/both")
        real = load_verifications(args.database_url)
        print(f"Loaded {len(real)} ground-truth verifications")
        if args.source == "db" and len(real) < MIN_REAL_ROWS_FOR_DB_ONLY:
            print(f"Warning: under {MIN_REAL_ROWS_FOR_DB_ONLY} labels; consider --source both")
        # Real labels outweigh synthetic ones.
        frames.append(pd.concat([real] * 5, ignore_index=True) if args.source == "both" else real)
    df = pd.concat(frames, ignore_index=True)

    X = build_features(df)
    y = df[LABEL_COLUMN].astype(int)
    stratify = y if y.nunique() > 1 and y.value_counts().min() >= 2 else None
    X_tr, X_te, y_tr, y_te = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=stratify
    )

    model = xgb.XGBClassifier(
        n_estimators=300,
        max_depth=4,
        learning_rate=0.05,
        subsample=0.9,
        colsample_bytree=0.9,
        eval_metric="auc",
        random_state=42,
    )
    model.fit(X_tr, y_tr, eval_set=[(X_te, y_te)], verbose=False)

    metrics = {"rows": len(df), "positive_rate": round(float(y.mean()), 4)}
    if y_te.nunique() > 1:
        metrics["test_auc"] = round(float(roc_auc_score(y_te, model.predict_proba(X_te)[:, 1])), 4)
    path = export_model(model, args.out, metrics)
    print(f"Saved {path} with metrics {metrics}")


if __name__ == "__main__":
    main()
