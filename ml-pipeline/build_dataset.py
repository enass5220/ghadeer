"""Build the FloodGuard training dataset as CSV.

    python build_dataset.py --bootstrap-synthetic                     # no database needed
    python build_dataset.py --database-url "$DATABASE_URL"            # real Misrata rows only
    python build_dataset.py --database-url "$DATABASE_URL" --bootstrap-synthetic

Real rows (read-only queries; nothing is written to the database):
  * ai_field_verifications: operator ground truth, flooded (1) or clear (0).
  * flood_reports: citizen crowd reports (label 1), active or already retired, whose
    vote-based confidence is at least --min-confidence (default 60 on the 0-100 scale: a
    report is filed at 75, +15 per confirmation, -25 per denial) and that no operator marked
    a false alarm. Each is matched to its road segment (or the nearest within 100 m).
  * hard negatives: --negatives-per-positive (4) random road segments with no flood evidence
    for every positive, with that positive's rain (label 0).
Each positive gets the rain of its own hour (precipitation_1h/3h/24h) and topsoil moisture
from Open-Meteo's free history APIs; if those are unreachable the nearest stored weather
poll is used. Real rows get sample_weight 5.0, synthetic rows 1.0.
"""

import argparse
import logging
import os
from pathlib import Path

from floodml.dataset import NEGATIVES_PER_POSITIVE, REAL_WEIGHT, assemble
from floodml.features import LABEL_COLUMN
from floodml.weather_history import backfill


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    p.add_argument("--no-db", action="store_true", help="ignore DATABASE_URL")
    p.add_argument("--bootstrap-synthetic", action="store_true")
    p.add_argument("--synthetic-rows", type=int, default=5000)
    p.add_argument("--min-confidence", type=float, default=60.0)
    p.add_argument("--negatives-per-positive", type=int, default=NEGATIVES_PER_POSITIVE)
    p.add_argument("--real-weight", type=float, default=REAL_WEIGHT)
    p.add_argument(
        "--no-weather-backfill",
        action="store_true",
        help="skip Open-Meteo history; use stored weather polls only",
    )
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "data" / "training.csv")
    a = p.parse_args()

    df = assemble(
        None if a.no_db else a.database_url,
        a.bootstrap_synthetic,
        a.synthetic_rows,
        a.seed,
        min_confidence=a.min_confidence,
        negatives_per_positive=a.negatives_per_positive,
        real_weight=a.real_weight,
        fetch_weather=None if a.no_weather_backfill else backfill,
    )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(a.out, index=False)
    counts = df.groupby("source").agg(
        rows=(LABEL_COLUMN, "size"),
        flooded=(LABEL_COLUMN, "sum"),
        weight=("sample_weight", "first"),
    )
    print(f"Wrote {len(df)} rows to {a.out}\n{counts.to_string()}")


if __name__ == "__main__":
    main()
