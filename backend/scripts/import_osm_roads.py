"""Import the real road network from OpenStreetMap into road_segments, with basin scores.

    cd backend
    DATABASE_URL=postgresql://... python -m scripts.import_osm_roads --replace-placeholders

Steps:
 1. Fetch public drivable roads in the bounding box from the free Overpass API
    (or read a saved Overpass JSON with --overpass-file).
 2. Split each way at junctions and cut pieces to at most --max-segment-m (default 250 m).
 3. Score each piece with the same formula as services/elevation.py: elevations sampled
    along the road and on a ring around its low point, from Copernicus GLO-30 (~30 m,
    decimal heights, free AWS open-data tiles downloaded once into --dem-dir; needs
    `pip install rasterio`). Points are snapped to the DEM's 1-arc-second grid, so
    neighbouring roads share lookups, and values are cached in the elevation_cells table.
    With --dem open-meteo (or without rasterio) heights come from the free Open-Meteo
    Elevation API instead (GLO-90, ~90 m, whole metres), throttled to stay under its free
    limits (600/min, 5,000/hour, 10,000/day). When the per-run budget or a daily limit
    runs out, the rest are stored unscored: run the script again the next day and it
    carries on from the cache.
 4. Upsert on (osm_way_id, osm_part): re-runs update rows in place and never touch
    ai_flood_probability, reports, telemetry or verifications.
 5. Optionally delete the hand-made sample segments (--replace-placeholders) and OSM rows
    that are no longer in OSM (--prune), then link unmatched flood reports and known flood
    spots to the nearest new segment.
 Then run scripts/enrich_terrain.py for the coastal, sabkha and catchment features.

Use --no-db with --geojson out.geojson for a dry run that writes nothing to a database.
"""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import quantiles

import httpx

from app.dburl import to_asyncpg_dsn
from services.elevation import (
    DEFAULT_NEIGHBORHOOD_RADIUS_M,
    DEFAULT_SAMPLE_SPACING_M,
    GRID_PER_DEGREE,
    OPEN_METEO_MAX_COORDS,
    BasinMetrics,
    Glo30,
    LonLat,
    compute_basin_metrics,
    ring_points,
    sample_line,
)
from services.osm_roads import (
    DEFAULT_MAX_SEGMENT_M,
    DRIVABLE_HIGHWAYS,
    MISRATA_BBOX,
    RoadPiece,
    build_overpass_query,
    parse_overpass,
    priority,
    split_ways,
)
from services.terrain_features import RESNAP_SPOTS_SQL

OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)
OPEN_METEO_ELEVATION_URL = os.environ.get(
    "OPEN_METEO_ELEVATION_URL", "https://api.open-meteo.com/v1/elevation"
)
USER_AGENT = "FloodGuard-road-import/1.0 (+https://github.com/enass5220/ghadeer)"
DEFAULT_DEM_DIR = Path(tempfile.gettempdir()) / "floodguard-glo30"
BASIN_HAZARD_ABOVE = 75.0  # app.queries.BASIN_RISK_HAZARD_ABOVE

Cell = tuple[int, int]  # (lat_idx, lon_idx)


# --------------------------------------------------------------------------- DEM grid


def cell_of(point: LonLat) -> Cell:
    lon, lat = point
    return round(lat * GRID_PER_DEGREE), round(lon * GRID_PER_DEGREE)


def cell_center(cell: Cell) -> LonLat:
    lat_idx, lon_idx = cell
    return lon_idx / GRID_PER_DEGREE, lat_idx / GRID_PER_DEGREE


class BudgetExhausted(Exception):
    """The per-run point budget or an Open-Meteo hourly/daily limit was reached."""


class RateLimiter:
    """Sliding-window limits on coordinates sent, per minute and per hour.

    Open-Meteo may count each coordinate of a multi-point request as one call, so the
    limits are on coordinates, not requests: the conservative reading of its terms.
    """

    def __init__(self, per_minute: int, per_hour: int, clock=time.monotonic, sleep=time.sleep):
        self.windows = ((60.0, per_minute, deque()), (3600.0, per_hour, deque()))
        self.clock, self.sleep = clock, sleep

    def wait_for(self, n: int) -> None:
        for span, limit, log in self.windows:
            if n > limit:
                raise ValueError(f"a request of {n} points exceeds the limit of {limit}")
            while True:
                now = self.clock()
                while log and log[0][0] <= now - span:
                    log.popleft()
                if sum(c for _, c in log) + n <= limit:
                    break
                self.sleep(log[0][0] + span - now + 0.05)
        now = self.clock()
        for _, _, log in self.windows:
            log.append((now, n))


@dataclass
class ElevationGrid:
    """Elevation per DEM grid cell, looked up on demand and cached.

    From GLO-30 when dem is set (no limits); otherwise from Open-Meteo through client,
    within budget and limiter.
    """

    client: httpx.Client | None
    limiter: RateLimiter | None
    budget: int  # most coordinates this run may send to Open-Meteo
    cache: dict[Cell, float] = field(default_factory=dict)
    new: dict[Cell, float] = field(default_factory=dict)
    sent: int = 0
    exhausted: str | None = None
    retry_sleep: float = 60.0
    dem: Glo30 | None = None

    def ensure(self, cells: Iterable[Cell]) -> None:
        """Fetch every cell not yet cached. Raises BudgetExhausted when out of calls."""
        missing = sorted({c for c in cells if c not in self.cache})
        if missing and self.dem is not None:
            values = self.dem.heights([cell_center(c) for c in missing])
            self.cache.update(zip(missing, values, strict=True))
            self.new.update(zip(missing, values, strict=True))
            return
        if missing and self.exhausted:
            raise BudgetExhausted(self.exhausted)
        for i in range(0, len(missing), OPEN_METEO_MAX_COORDS):
            chunk = missing[i : i + OPEN_METEO_MAX_COORDS]
            if self.client is None:
                self.exhausted = "no elevation source (offline run)"
                raise BudgetExhausted(self.exhausted)
            if self.sent + len(chunk) > self.budget:
                self.exhausted = f"per-run budget of {self.budget} points used"
                raise BudgetExhausted(self.exhausted)
            values = self._fetch(chunk)
            self.sent += len(chunk)
            for cell, value in zip(chunk, values, strict=True):
                self.cache[cell] = value
                self.new[cell] = value

    def _fetch(self, chunk: Sequence[Cell]) -> list[float]:
        points = [cell_center(c) for c in chunk]
        params = {
            "latitude": ",".join(f"{lat:.6f}" for _, lat in points),
            "longitude": ",".join(f"{lon:.6f}" for lon, _ in points),
        }
        for attempt in range(5):
            if self.limiter:
                self.limiter.wait_for(len(chunk))
            try:
                resp = self.client.get(OPEN_METEO_ELEVATION_URL, params=params)
            except httpx.TransportError:
                if attempt == 4:
                    raise
                time.sleep(2**attempt)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                reason = _reason(resp)
                if resp.status_code == 429 and ("hour" in reason or "dai" in reason):
                    self.exhausted = f"Open-Meteo limit: {reason}"
                    raise BudgetExhausted(self.exhausted)
                if attempt < 4:
                    time.sleep(self.retry_sleep if resp.status_code == 429 else 2**attempt)
                    continue
            resp.raise_for_status()
            values = resp.json()["elevation"]
            if len(values) != len(chunk):
                raise ValueError("Open-Meteo returned a different number of elevations")
            return [float(v) for v in values]
        raise RuntimeError("unreachable")

    def at(self, point: LonLat) -> float:
        return self.cache[cell_of(point)]


def _reason(resp: httpx.Response) -> str:
    try:
        return str(resp.json().get("reason", "")).lower()
    except ValueError:
        return resp.text[:200].lower()


# --------------------------------------------------------------------------- scoring


@dataclass
class Scored:
    piece: RoadPiece
    profile: list[dict[str, float]] | None = None
    min_elevation: float | None = None
    max_elevation: float | None = None
    metrics: BasinMetrics | None = None


def score_pieces(
    pieces: Sequence[RoadPiece],
    grid: ElevationGrid,
    spacing_m: float = DEFAULT_SAMPLE_SPACING_M,
    radius_m: float = DEFAULT_NEIGHBORHOOD_RADIUS_M,
) -> list[Scored]:
    """Score a batch with two bulk elevation passes: road samples, then the low-point rings.

    Pieces whose elevations cannot all be fetched (budget used up) come back unscored.
    """
    samples = {id(p): sample_line(p.coords, spacing_m) for p in pieces}
    try:
        grid.ensure(cell_of(pt) for s in samples.values() for _, pt in s)
    except BudgetExhausted:
        pass
    rings: dict[int, list[LonLat]] = {}
    for p in pieces:
        s = samples[id(p)]
        if all(cell_of(pt) in grid.cache for _, pt in s):
            elev = [grid.at(pt) for _, pt in s]
            low = s[min(range(len(elev)), key=elev.__getitem__)][1]
            rings[id(p)] = ring_points(low, radius_m)
    try:
        grid.ensure(cell_of(pt) for ring in rings.values() for pt in ring)
    except BudgetExhausted:
        pass

    out: list[Scored] = []
    for p in pieces:
        ring = rings.get(id(p))
        if ring is None or not all(cell_of(pt) in grid.cache for pt in ring):
            out.append(Scored(p))
            continue
        s = samples[id(p)]
        elev = [grid.at(pt) for _, pt in s]
        length = max(s[-1][0], 0.1)
        out.append(
            Scored(
                piece=p,
                profile=[
                    {"dist_m": d, "elevation_m": round(e, 2)}
                    for (d, _), e in zip(s, elev, strict=True)
                ],
                min_elevation=round(min(elev), 2),
                max_elevation=round(max(elev), 2),
                metrics=compute_basin_metrics(elev, length, [grid.at(pt) for pt in ring]),
            )
        )
    return out


# --------------------------------------------------------------------------- Overpass


def fetch_overpass(
    query: str,
    endpoints: Sequence[str] = OVERPASS_ENDPOINTS,
    transport=None,
    rounds: int = 4,
    sleep=time.sleep,
) -> dict:
    """POST the query to each endpoint in turn until one answers.

    Public Overpass servers often answer 429/502/504 under load, so the endpoint list is
    retried for a few rounds with a growing pause (30 s, 60 s, 90 s).
    """
    errors = []
    with httpx.Client(
        timeout=300, headers={"User-Agent": USER_AGENT}, transport=transport
    ) as client:
        for attempt in range(rounds):
            if attempt:
                print(f"Overpass busy, retrying in {30 * attempt} s ...", flush=True)
                sleep(30 * attempt)
            for url in endpoints:
                try:
                    resp = client.post(url, data={"data": query})
                    resp.raise_for_status()
                    data = resp.json()
                    if "elements" not in data:
                        raise ValueError(data.get("remark", "no elements in response"))
                    return data
                except (httpx.HTTPError, ValueError) as exc:
                    errors.append(f"{url}: {str(exc).splitlines()[0]}")
    raise RuntimeError("every Overpass endpoint failed:\n  " + "\n  ".join(errors[-8:]))


# --------------------------------------------------------------------------- database

# Unscored this run and the road has not moved: keep the earlier terrain values.
_KEEP = "$7::numeric IS NULL AND ST_Equals(road_segments.geom, EXCLUDED.geom)"
UPSERT_SQL = (
    """
INSERT INTO road_segments (road_name, geom, elevation_profile, min_elevation, max_elevation,
                           baseline_speed_kmh, basin_risk_score, osm_way_id, osm_part, highway,
                           highway_type, surface_type, is_underpass_or_ford, osm_imported_at)
VALUES ($1, ST_GeomFromText($2, 4326), $3::jsonb, $4, $5, $6, COALESCE($7::numeric, 0),
        $8, $9, $10, $10, $11, $12, NOW())
ON CONFLICT (osm_way_id, osm_part) DO UPDATE SET
    road_name          = EXCLUDED.road_name,
    baseline_speed_kmh = EXCLUDED.baseline_speed_kmh,
    highway            = EXCLUDED.highway,
    highway_type       = EXCLUDED.highway_type,
    surface_type       = EXCLUDED.surface_type,
    is_underpass_or_ford = EXCLUDED.is_underpass_or_ford,
    osm_imported_at    = EXCLUDED.osm_imported_at,
"""
    + ",\n".join(
        f"    {col} = CASE WHEN {_KEEP} THEN road_segments.{col} ELSE EXCLUDED.{col} END"
        for col in ("elevation_profile", "min_elevation", "max_elevation", "basin_risk_score")
    )
    + ",\n    geom = EXCLUDED.geom\n"
)

RESNAP_SQL = """
UPDATE flood_reports r SET segment_id = (
    SELECT s.segment_id FROM road_segments s
    WHERE ST_DWithin(s.geom::geography, r.geom::geography, $1)
    ORDER BY s.geom::geography <-> r.geom::geography
    LIMIT 1)
WHERE r.segment_id IS NULL
"""


async def load_cache(conn) -> dict[Cell, float]:
    rows = await conn.fetch("SELECT lat_idx, lon_idx, elevation_m FROM elevation_cells")
    return {(r["lat_idx"], r["lon_idx"]): float(r["elevation_m"]) for r in rows}


async def save_cells(conn, cells: dict[Cell, float]) -> None:
    if cells:
        await conn.executemany(
            "INSERT INTO elevation_cells (lat_idx, lon_idx, elevation_m) VALUES ($1, $2, $3) "
            "ON CONFLICT (lat_idx, lon_idx) DO UPDATE SET elevation_m = EXCLUDED.elevation_m, "
            "fetched_at = NOW()",
            [(a, b, v) for (a, b), v in cells.items()],
        )


async def upsert(conn, scored: Sequence[Scored]) -> None:
    await conn.executemany(
        UPSERT_SQL,
        [
            (
                s.piece.road_name,
                s.piece.wkt(),
                json.dumps(s.profile) if s.profile is not None else None,
                s.min_elevation,
                s.max_elevation,
                s.piece.baseline_speed_kmh,
                s.metrics.basin_score if s.metrics else None,
                s.piece.osm_way_id,
                s.piece.part,
                s.piece.highway,
                s.piece.surface_type,
                s.piece.is_underpass_or_ford,
            )
            for s in scored
        ],
    )


async def finish(
    conn, keys: Sequence[tuple[int, int]], replace: bool, prune: bool, snap_m: float
) -> dict[str, int]:
    """Deletes requested by flags, then link reports that lost their segment."""
    counts = {
        "placeholders_deleted": 0,
        "stale_osm_deleted": 0,
        "reports_relinked": 0,
        "known_spots_relinked": 0,
    }
    async with conn.transaction():
        if replace:
            res = await conn.execute("DELETE FROM road_segments WHERE osm_way_id IS NULL")
            counts["placeholders_deleted"] = int(res.split()[-1])
        if prune:
            res = await conn.execute(
                """DELETE FROM road_segments s WHERE s.osm_way_id IS NOT NULL
                   AND NOT EXISTS (SELECT 1 FROM unnest($1::bigint[], $2::int[]) k(w, p)
                                   WHERE k.w = s.osm_way_id AND k.p = s.osm_part)""",
                [k[0] for k in keys],
                [k[1] for k in keys],
            )
            counts["stale_osm_deleted"] = int(res.split()[-1])
        res = await conn.execute(RESNAP_SQL, snap_m)
        counts["reports_relinked"] = int(res.split()[-1])
        res = await conn.execute(RESNAP_SPOTS_SQL, snap_m)
        counts["known_spots_relinked"] = int(res.split()[-1])
    return counts


# --------------------------------------------------------------------------- reporting


def summarize(scored: Sequence[Scored]) -> str:
    done = [s for s in scored if s.metrics]
    lines = [f"segments: {len(scored)}, scored: {len(done)}, unscored: {len(scored) - len(done)}"]
    per_class: dict[str, list[int]] = {}
    for s in scored:
        c = per_class.setdefault(s.piece.highway, [0, 0, 0])
        c[0] += 1
        c[1] += 1 if s.metrics else 0
        c[2] += round(s.piece.length_m)
    lines.append("by class (segments / scored / km):")
    lines += [f"  {h:>15}: {n:6d} {k:6d} {m / 1000:8.1f}" for h, (n, k, m) in per_class.items()]
    if len(done) >= 2:
        for label, values in (
            ("basin score", [s.metrics.basin_score for s in done]),
            ("depression depth (m)", [s.metrics.depression_depth for s in done]),
            ("delta_h (m)", [s.metrics.delta_h for s in done]),
        ):
            q = quantiles(values, n=100, method="inclusive")
            lines.append(
                f"{label:>21}: min {min(values):.2f}  p50 {q[49]:.2f}  p90 {q[89]:.2f}  "
                f"p99 {q[98]:.2f}  max {max(values):.2f}"
            )
        for cut in (25, 50, BASIN_HAZARD_ABOVE):
            n = sum(s.metrics.basin_score > cut for s in done)
            lines.append(f"  basin score > {cut:g}: {n} ({100 * n / len(done):.1f}%)")
        lines.append("deepest 10:")
        for s in sorted(done, key=lambda s: -s.metrics.basin_score)[:10]:
            m = s.metrics
            lines.append(
                f"  {m.basin_score:6.2f}  depth {m.depression_depth:5.2f} m  dh {m.delta_h:5.2f} m"
                f"  way {s.piece.osm_way_id}/{s.piece.part}  {s.piece.highway}  {s.piece.road_name}"
            )
    return "\n".join(lines)


def write_geojson(path: Path, scored: Sequence[Scored]) -> None:
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [list(c) for c in s.piece.coords]},
            "properties": {
                "osm_way_id": s.piece.osm_way_id,
                "osm_part": s.piece.part,
                "road_name": s.piece.road_name,
                "highway": s.piece.highway,
                "baseline_speed_kmh": s.piece.baseline_speed_kmh,
                "length_m": round(s.piece.length_m, 1),
                "min_elevation": s.min_elevation,
                "max_elevation": s.max_elevation,
                "basin_risk_score": s.metrics.basin_score if s.metrics else None,
                "depression_depth": s.metrics.depression_depth if s.metrics else None,
                "delta_h": s.metrics.delta_h if s.metrics else None,
                "steepness_ratio": s.metrics.steepness_ratio if s.metrics else None,
            },
        }
        for s in scored
    ]
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))


# --------------------------------------------------------------------------- main


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Import OpenStreetMap roads into road_segments with basin scores.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--bbox", default=",".join(map(str, MISRATA_BBOX)), help="south,west,north,east")
    p.add_argument(
        "--highways",
        default=",".join(DRIVABLE_HIGHWAYS),
        help="OSM highway classes to import, comma-separated",
    )
    p.add_argument(
        "--overpass-file",
        type=Path,
        help="read this saved Overpass JSON instead of querying Overpass",
    )
    p.add_argument("--save-overpass", type=Path, help="also save the Overpass response here")
    p.add_argument("--max-segment-m", type=float, default=DEFAULT_MAX_SEGMENT_M)
    p.add_argument("--limit", type=int, help="only the first N segments, major roads first")
    p.add_argument(
        "--budget",
        type=int,
        default=9000,
        help="most coordinates to send to Open-Meteo in this run",
    )
    p.add_argument("--points-per-minute", type=int, default=500)
    p.add_argument("--points-per-hour", type=int, default=4500)
    p.add_argument("--batch", type=int, default=400, help="segments scored and saved per batch")
    p.add_argument(
        "--replace-placeholders",
        action="store_true",
        help="delete hand-made segments (no osm_way_id), e.g. the sample seed",
    )
    p.add_argument(
        "--prune",
        action="store_true",
        help="delete OSM segments not in this import (a full run, no --limit)",
    )
    p.add_argument(
        "--snap-m",
        type=float,
        default=50.0,
        help="relink orphaned reports to a segment within this distance",
    )
    p.add_argument("--no-db", action="store_true", help="dry run: no database reads or writes")
    p.add_argument(
        "--offline",
        action="store_true",
        help="fetch no elevations; score only from cached ones",
    )
    add_dem_args(p)
    p.add_argument(
        "--elevation-cache-file",
        type=Path,
        help="JSON elevation cache for --no-db runs (read and updated)",
    )
    p.add_argument("--geojson", type=Path, help="write the segments and scores here")
    a = p.parse_args(argv)
    if a.prune and a.limit:
        p.error("--prune needs a full import; drop --limit")
    return a


def load_pieces(a: argparse.Namespace) -> list[RoadPiece]:
    bbox = tuple(float(v) for v in a.bbox.split(","))
    highways = [h.strip() for h in a.highways.split(",") if h.strip()]
    if a.overpass_file:
        data = json.loads(a.overpass_file.read_text(encoding="utf-8"))
    else:
        print(f"querying Overpass for {', '.join(highways)} in {bbox} ...", flush=True)
        data = fetch_overpass(build_overpass_query(bbox, highways))
        if a.save_overpass:
            a.save_overpass.write_text(json.dumps(data), encoding="utf-8")
    allowed = set(highways)
    ways = [w for w in parse_overpass(data) if w.highway in allowed]
    pieces = sorted(split_ways(ways, a.max_segment_m), key=priority)
    print(f"{len(ways)} OSM ways -> {len(pieces)} segments", flush=True)
    return pieces[: a.limit] if a.limit else pieces


def _read_cache_file(path: Path | None) -> dict[Cell, float]:
    if not path or not path.exists():
        return {}
    raw = json.loads(path.read_text())
    if raw.get("grid_per_degree") != GRID_PER_DEGREE:
        print(f"ignoring {path}: cached on another DEM grid", flush=True)
        return {}
    return {tuple(map(int, k.split(","))): float(v) for k, v in raw["cells"].items()}


def _write_cache_file(path: Path | None, cache: dict[Cell, float]) -> None:
    if path:
        cells = {f"{a},{b}": v for (a, b), v in cache.items()}
        path.write_text(json.dumps({"grid_per_degree": GRID_PER_DEGREE, "cells": cells}))


def add_dem_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--dem",
        choices=("glo30", "open-meteo"),
        default="glo30",
        help="elevation source: Copernicus GLO-30 tiles (30 m) or Open-Meteo (90 m)",
    )
    p.add_argument("--dem-dir", type=Path, default=DEFAULT_DEM_DIR, help="GLO-30 tile cache")


def make_dem(a: argparse.Namespace, client: httpx.Client | None) -> Glo30 | None:
    """The GLO-30 source, or None to use Open-Meteo (asked for, offline, or no rasterio)."""
    if client is None or a.dem != "glo30":
        return None
    try:
        return Glo30(a.dem_dir, client)
    except ImportError:
        print("rasterio is not installed: using Open-Meteo (90 m) elevations", flush=True)
        return None


async def run(a: argparse.Namespace) -> int:
    pieces = load_pieces(a)
    if not pieces:
        print("no roads found: check --bbox and --highways", file=sys.stderr)
        return 1

    conn = None
    if not a.no_db:
        url = os.environ.get("DATABASE_URL")
        if not url:
            print("DATABASE_URL is not set (or pass --no-db for a dry run)", file=sys.stderr)
            return 2
        import asyncpg

        conn = await asyncpg.connect(to_asyncpg_dsn(url), timeout=30, statement_cache_size=0)

    client = None if a.offline else httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})
    dem = make_dem(a, client)
    try:
        cache = await load_cache(conn) if conn else {}
        cache |= _read_cache_file(a.elevation_cache_file)
        grid = ElevationGrid(
            client=client,
            limiter=RateLimiter(a.points_per_minute, a.points_per_hour),
            budget=a.budget,
            cache=cache,
            dem=dem,
        )
        print(f"{len(cache)} cached elevation cells", flush=True)
        scored: list[Scored] = []
        for i in range(0, len(pieces), a.batch):
            batch = score_pieces(pieces[i : i + a.batch], grid)
            scored.extend(batch)
            if conn:
                async with conn.transaction():
                    await save_cells(conn, grid.new)
                    await upsert(conn, batch)
            grid.new.clear()
            _write_cache_file(a.elevation_cache_file, grid.cache)
            print(
                f"  {i + len(batch)}/{len(pieces)} saved, "
                f"{sum(1 for s in scored if s.metrics)} scored, {grid.sent} points fetched",
                flush=True,
            )
        if grid.exhausted:
            print(
                f"stopped fetching elevations: {grid.exhausted}. Unscored segments keep "
                "their old score (0 if new). Run again later to finish from the cache."
            )
        if conn:
            counts = await finish(
                conn,
                [(p.osm_way_id, p.part) for p in pieces],
                a.replace_placeholders,
                a.prune,
                a.snap_m,
            )
            print(", ".join(f"{k}: {v}" for k, v in counts.items()))
        if a.geojson:
            write_geojson(a.geojson, scored)
        print(summarize(scored))
    finally:
        if dem:
            dem.close()
        if client:
            client.close()
        if conn:
            await conn.close()
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Arabic road names on a Windows console
    a = parse_args(argv)
    sys.exit(asyncio.run(run(a)))


if __name__ == "__main__":
    main()
