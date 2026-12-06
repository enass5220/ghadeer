"""Build the FloodGuard training dataset as CSV.

    python build_dataset.py --bootstrap-synthetic                     # no database needed
    python build_dataset.py --database-url "$DATABASE_URL"            # verified labels only
    python build_dataset.py --database-url "$DATABASE_URL" --bootstrap-synthetic

Real rows come from ai_field_verifications joined with road_segments (basin score,
elevations, slope) and the nearest weather observation (soil moisture).
"""

import argparse
import logging
import os
from pathlib import Path

from floodml.dataset import assemble
from floodml.features import LABEL_COLUMN


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--database-url", default=os.environ.get("DATABASE_URL"))
    p.add_argument("--no-db", action="store_true", help="ignore DATABASE_URL")
    p.add_argument("--bootstrap-synthetic", action="store_true")
    p.add_argument("--synthetic-rows", type=int, default=5000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "data" / "training.csv")
    a = p.parse_args()

    df = assemble(
        None if a.no_db else a.database_url, a.bootstrap_synthetic, a.synthetic_rows, a.seed
    )
    a.out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(a.out, index=False)
    counts = df.groupby("source")[LABEL_COLUMN].agg(["count", "mean"]).round(3)
    print(f"Wrote {len(df)} rows to {a.out}\n{counts.to_string()}")


if __name__ == "__main__":
    main()
