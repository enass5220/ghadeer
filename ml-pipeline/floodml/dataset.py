"""Assemble the training table from real Misrata data and/or synthetic bootstrap rows.

Real rows (sample_weight = REAL_WEIGHT, 5.0 by default):
  * source "verified":      operator field verifications, flooded or clear, and roads the
                            AI flagged that two drivers agreed were dry (data.VERIFICATIONS_SQL).
  * source "crowd_report":  trusted citizen flood reports, label 1 (see data.REPORTS_SQL).
  * source "known_spot":    known flood spots (migration 011) on roads no row above records
                            flooded, label 1, at the last time water was seen there: places
                            whose reports were cleared or deleted still teach the model.
  * source "hard_negative": for every positive above, NEGATIVES_PER_POSITIVE random road
                            segments with no flood evidence, label 0, under the same rain.
                            They teach the model that the storm alone did not flood every
                            road: the terrain of the reported roads is what differs.
Synthetic rows (sample_weight = 1.0): source "synthetic", hydrology-rule bootstrap.

Every positive gets the rain of its own hour from Open-Meteo's history (weather_history).
"""

import logging
from collections.abc import Callable

import numpy as np
import pandas as pd

from floodml.data import RealTables, load_real_tables, synthetic_dataset
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN, build_features
from floodml.weather_history import WEATHER_COLUMNS, apply_backfill, backfill

log = logging.getLogger("floodml")

REAL_WEIGHT = 5.0
SYNTHETIC_WEIGHT = 1.0
NEGATIVES_PER_POSITIVE = 4

OUTPUT_COLUMNS = [
    *FEATURE_COLUMNS,
    LABEL_COLUMN,
    "source",
    "sample_weight",
    "verification_id",
    "report_id",
    "spot_id",
    "segment_id",
    "event_at",
]
_TERRAIN_INPUTS = [
    "basin_risk_score",
    "min_elevation",
    "max_elevation",
    "length_m",
    "is_underpass_or_ford",
    "upstream_catchment_score",
    "distance_to_coast_km",
    "near_lowland_or_sabkha",
]


def real_rows(
    tables: RealTables,
    negatives_per_positive: int = NEGATIVES_PER_POSITIVE,
    seed: int = 7,
    fetch_weather: Callable | None = backfill,
) -> pd.DataFrame:
    """Raw (pre-feature) real rows: verifications, crowd reports and hard negatives.

    fetch_weather=None skips the Open-Meteo backfill (stored weather only).
    """
    frames = []
    ver = tables.verifications.copy()
    if not ver.empty:
        ver["source"] = "verified"
        if fetch_weather is not None:
            # Keep the rain the operator logged at the time; backfill the 3h total and gaps.
            ver = apply_backfill(
                ver,
                prefer_existing=("precipitation_1h_mm", "precipitation_24h_mm"),
                fetch=fetch_weather,
            )
        frames.append(ver)
    rep = tables.reports.copy()
    if not rep.empty:
        rep["source"] = "crowd_report"
        rep[LABEL_COLUMN] = True
        if fetch_weather is not None:
            rep = apply_backfill(rep, fetch=fetch_weather)
        for c in ("precipitation_1h_mm", "precipitation_24h_mm"):
            stored = rep.get(f"stored_{c}")
            if stored is not None:
                rep[c] = rep.get(c, pd.Series(np.nan, index=rep.index)).fillna(stored)
        frames.append(rep)
    spots = known_spot_rows(tables.known_spots, frames)
    if not spots.empty:
        if fetch_weather is not None:
            spots = apply_backfill(spots, fetch=fetch_weather)
        for c in ("precipitation_1h_mm", "precipitation_24h_mm"):
            stored = spots.get(f"stored_{c}")
            if stored is not None:
                spots[c] = spots.get(c, pd.Series(np.nan, index=spots.index)).fillna(stored)
        frames.append(spots)
    if not frames:
        return pd.DataFrame()
    real = pd.concat(frames, ignore_index=True)
    for c in WEATHER_COLUMNS:
        if c not in real:
            real[c] = np.nan
    # A flood with unknown rain would teach the model that roads flood in dry weather.
    missing = real["precipitation_1h_mm"].isna() & real[LABEL_COLUMN].astype(bool)
    if missing.any():
        log.warning(
            "Skipping %d flooded rows with no rain data (Open-Meteo unreachable and no "
            "stored weather poll within 3 hours)",
            int(missing.sum()),
        )
        real = real[~missing].reset_index(drop=True)
    negatives = hard_negatives(real, tables.segments, negatives_per_positive, seed)
    return pd.concat([real, negatives], ignore_index=True)


def known_spot_rows(spots: pd.DataFrame | None, frames: list[pd.DataFrame]) -> pd.DataFrame:
    """Positives from known flood spots whose road no verification or report row in `frames`
    already records flooded (one flood is never counted twice). One row per road."""
    if spots is None or spots.empty:
        return pd.DataFrame()
    flooded = set()
    for f in frames:
        if "segment_id" in f and LABEL_COLUMN in f:
            flooded |= set(f.loc[f[LABEL_COLUMN].astype(bool), "segment_id"].dropna().astype(int))
    out = spots[~spots["segment_id"].astype(int).isin(flooded)]
    out = out.sort_values("event_at").drop_duplicates("segment_id", keep="last").copy()
    out["source"] = "known_spot"
    out[LABEL_COLUMN] = True
    return out.reset_index(drop=True)


def hard_negatives(
    real: pd.DataFrame, segments: pd.DataFrame, per_positive: int, seed: int = 7
) -> pd.DataFrame:
    """`per_positive` unflooded segments for every positive row, with that row's weather.

    Candidates are segments with no flood evidence (SEGMENTS_SQL.negative_candidate) and not
    a positive's own segment. Within one storm hour a segment is drawn at most once.
    """
    if per_positive <= 0 or real.empty or segments is None or segments.empty:
        return pd.DataFrame()
    positives = real[real[LABEL_COLUMN].astype(bool)]
    if positives.empty:
        return pd.DataFrame()
    pos_segments = set(positives["segment_id"].dropna().astype(int))
    ok = ~segments["segment_id"].isin(pos_segments)
    if "negative_candidate" in segments:
        ok &= segments["negative_candidate"].astype(bool)
    pool = segments[ok].reset_index(drop=True)
    if pool.empty:
        log.warning("No unflooded road segments to sample hard negatives from")
        return pd.DataFrame()

    rng = np.random.default_rng(seed)
    hours = pd.to_datetime(positives["event_at"], utc=True).dt.floor("h")
    out = []
    for _, group in positives.groupby(hours, sort=True):
        need = per_positive * len(group)
        picks = rng.choice(len(pool), size=min(need, len(pool)), replace=False)
        for k, seg_idx in enumerate(picks):
            pos = group.iloc[k // per_positive]
            seg = pool.iloc[int(seg_idx)]
            row = {c: seg.get(c) for c in _TERRAIN_INPUTS}
            row.update({c: pos.get(c) for c in WEATHER_COLUMNS})
            row.update(
                segment_id=int(seg["segment_id"]),
                event_at=pos["event_at"],
                source="hard_negative",
                **{LABEL_COLUMN: False},
            )
            out.append(row)
    if len(out) < per_positive * len(positives):
        log.warning(
            "Only %d unflooded segments available: %d hard negatives instead of %d",
            len(pool),
            len(out),
            per_positive * len(positives),
        )
    return pd.DataFrame(out)


def assemble(
    database_url: str | None,
    bootstrap_synthetic: bool,
    synthetic_rows: int = 5000,
    seed: int = 7,
    *,
    tables: RealTables | None = None,
    include_reports: bool = True,
    min_confidence: float = 60.0,
    negatives_per_positive: int = NEGATIVES_PER_POSITIVE,
    real_weight: float = REAL_WEIGHT,
    fetch_weather: Callable | None = backfill,
) -> pd.DataFrame:
    """Rows with FEATURE_COLUMNS, the label, `source`, `sample_weight` and ids.

    `tables` supplies the real data directly (tests); otherwise it is read from database_url.
    """
    frames = []
    if tables is None and database_url:
        tables = load_real_tables(
            database_url, reports=include_reports, min_confidence=min_confidence
        )
    if tables is not None:
        real = real_rows(tables, negatives_per_positive, seed, fetch_weather)
        if not real.empty:
            real["sample_weight"] = real_weight
            counts = real["source"].value_counts().to_dict()
            log.info("Real Misrata rows: %s", counts)
            frames.append(real)
        else:
            log.warning("The database has no usable verifications or crowd reports yet")
    if bootstrap_synthetic:
        syn = synthetic_dataset(synthetic_rows, seed)
        syn["sample_weight"] = SYNTHETIC_WEIGHT
        frames.append(syn)
        log.info("Generated %d synthetic bootstrap rows", synthetic_rows)
    if not frames:
        if database_url or tables is not None:
            raise ValueError("No training rows found")
        raise ValueError("No data source: give a database URL and/or --bootstrap-synthetic")
    raw = pd.concat(frames, ignore_index=True)
    out = build_features(raw)
    out[LABEL_COLUMN] = raw[LABEL_COLUMN].astype(bool).to_numpy()
    for c in OUTPUT_COLUMNS[len(FEATURE_COLUMNS) + 1 :]:
        out[c] = raw[c].to_numpy() if c in raw else None
    return out[OUTPUT_COLUMNS]
