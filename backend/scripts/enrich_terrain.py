"""Enrich road_segments with free terrain, drainage and coastal flood features.

    cd backend
    DATABASE_URL=postgresql://... python -m scripts.enrich_terrain
    python -m scripts.enrich_terrain --overpass-file tests/fixtures/overpass_terrain.json --offline

Run after the road import (scripts/import_osm_roads.py). Steps (services/terrain_features.py
has the formulas):
 1. One Overpass query (free): road tags, ford nodes, and coastline / sabkha / wetland /
    lowland-basin features around Misrata. Or read a saved response with --overpass-file
    (offline runs and tests). If every Overpass server fails, the run carries on with the
    features already stored and leaves road tags as they are.
 2. Upsert the features into coastal_features; write highway_type, surface_type and
    is_underpass_or_ford onto the road segments by OSM way id; mark segments with a ford node.
 3. Make sure the DEM cells within 250 m of each segment's low point are cached in
    elevation_cells (Copernicus GLO-30 by default; with --dem open-meteo the free API,
    throttled, --budget points per run; --offline fetches nothing and uses the cache).
 4. In PostGIS: distance_to_coast_km, near_lowland_or_sabkha, upstream_catchment_score.
 5. Link known flood spots that lost their road to the nearest segment within --snap-m.

Re-running is safe: everything is recomputed in place.
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import httpx

from app.dburl import to_asyncpg_dsn
from scripts.import_osm_roads import (
    USER_AGENT,
    BudgetExhausted,
    ElevationGrid,
    RateLimiter,
    add_dem_args,
    fetch_overpass,
    load_cache,
    make_dem,
    save_cells,
)
from services.elevation import GRID_PER_DEGREE
from services.osm_roads import DRIVABLE_HIGHWAYS, MISRATA_BBOX
from services.terrain_features import (
    CATCHMENT_FULL_SLOPE,
    CATCHMENT_MIN_CELLS,
    CATCHMENT_MIN_DISTANCE_M,
    CATCHMENT_RADIUS_M,
    CATCHMENT_SQL,
    COAST_SQL,
    FORD_NODE_SNAP_M,
    FORD_NODES_SQL,
    HIGHWAY_FALLBACK_SQL,
    LOW_POINTS_SQL,
    LOWLAND_SQL,
    NEAR_LOWLAND_M,
    RESNAP_SPOTS_SQL,
    ROAD_TAGS_SQL,
    STAMP_SQL,
    UPSERT_FEATURE_SQL,
    EnrichmentData,
    build_enrichment_query,
    cells_within,
    parse_enrichment,
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Add terrain, drainage and coastal features to road_segments.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--bbox", default=",".join(map(str, MISRATA_BBOX)), help="south,west,north,east")
    p.add_argument("--highways", default=",".join(DRIVABLE_HIGHWAYS))
    p.add_argument("--overpass-file", type=Path, help="read this saved Overpass JSON instead")
    p.add_argument("--save-overpass", type=Path, help="also save the Overpass response here")
    p.add_argument("--budget", type=int, default=3000, help="most Open-Meteo points this run")
    p.add_argument("--points-per-minute", type=int, default=500)
    p.add_argument("--points-per-hour", type=int, default=4500)
    p.add_argument("--offline", action="store_true", help="fetch no elevations")
    add_dem_args(p)
    p.add_argument("--near-lowland-m", type=float, default=NEAR_LOWLAND_M)
    p.add_argument("--snap-m", type=float, default=50.0, help="relink orphaned known spots")
    return p.parse_args(argv)


def load_overpass(a: argparse.Namespace) -> EnrichmentData | None:
    if a.overpass_file:
        return parse_enrichment(json.loads(a.overpass_file.read_text(encoding="utf-8")))
    bbox = tuple(float(v) for v in a.bbox.split(","))
    highways = [h.strip() for h in a.highways.split(",") if h.strip()]
    print(f"querying Overpass for road tags and coastal features around {bbox} ...", flush=True)
    try:
        data = fetch_overpass(build_enrichment_query(bbox, highways))
    except RuntimeError as exc:
        print(f"Overpass unavailable, keeping stored features and tags: {exc}", flush=True)
        return None
    if a.save_overpass:
        a.save_overpass.write_text(json.dumps(data), encoding="utf-8")
    return parse_enrichment(data)


async def apply_osm(conn, data: EnrichmentData) -> dict[str, int]:
    counts = {"features": len(data.features), "road_ways": 0, "ford_segments": 0}
    async with conn.transaction():
        if data.features:
            await conn.executemany(
                UPSERT_FEATURE_SQL,
                [(f.feature_type, f.name, f.osm_ref, f.wkt) for f in data.features],
            )
        if data.road_tags:
            ids = list(data.road_tags)
            attrs = [data.road_tags[i] for i in ids]
            res = await conn.execute(
                ROAD_TAGS_SQL,
                ids,
                [a.highway_type for a in attrs],
                [a.surface_type for a in attrs],
                [a.is_underpass_or_ford for a in attrs],
            )
            counts["road_ways"] = int(res.split()[-1])
        if data.ford_nodes:
            res = await conn.execute(
                FORD_NODES_SQL,
                [x for x, _ in data.ford_nodes],
                [y for _, y in data.ford_nodes],
                FORD_NODE_SNAP_M,
            )
            counts["ford_segments"] = int(res.split()[-1])
        await conn.execute(HIGHWAY_FALLBACK_SQL)
    return counts


async def cache_catchment_cells(conn, grid: ElevationGrid) -> int:
    """Fetch the DEM cells around every segment's low point that are not cached yet.
    Returns how many were fetched; stops quietly when the budget runs out."""
    lows = await conn.fetch(LOW_POINTS_SQL)
    needed = {c for r in lows for c in cells_within((r["lon"], r["lat"]), CATCHMENT_RADIUS_M)}
    try:
        grid.ensure(needed)
    except BudgetExhausted as exc:
        print(f"stopped fetching elevations: {exc}. Run again later to finish.", flush=True)
    finally:
        if grid.new:
            await save_cells(conn, grid.new)
    return len(grid.new)


async def compute(conn, near_lowland_m: float, snap_m: float) -> dict[str, int]:
    async with conn.transaction():
        await conn.execute(COAST_SQL)
        await conn.execute(LOWLAND_SQL, near_lowland_m)
        await conn.execute(
            CATCHMENT_SQL,
            CATCHMENT_RADIUS_M,
            CATCHMENT_MIN_DISTANCE_M,
            CATCHMENT_FULL_SLOPE,
            CATCHMENT_MIN_CELLS,
            float(GRID_PER_DEGREE),
        )
        await conn.execute(STAMP_SQL)
        relinked = await conn.execute(RESNAP_SPOTS_SQL, snap_m)
        row = await conn.fetchrow(
            """SELECT COUNT(*) AS segments,
                      COUNT(*) FILTER (WHERE distance_to_coast_km IS NOT NULL) AS with_coast,
                      COUNT(*) FILTER (WHERE distance_to_coast_km < 1) AS within_1km_of_coast,
                      COUNT(*) FILTER (WHERE near_lowland_or_sabkha) AS near_lowland_or_sabkha,
                      COUNT(*) FILTER (WHERE is_underpass_or_ford) AS underpass_or_ford,
                      COUNT(*) FILTER (WHERE upstream_catchment_score > 0) AS with_catchment,
                      COUNT(*) FILTER (WHERE upstream_catchment_score >= 50) AS catchment_50_up
               FROM road_segments"""
        )
    return {**dict(row), "known_spots_relinked": int(relinked.split()[-1])}


async def run(a: argparse.Namespace, elevation_transport: httpx.BaseTransport | None = None) -> int:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    data = load_overpass(a)

    import asyncpg

    conn = await asyncpg.connect(to_asyncpg_dsn(url), timeout=30, statement_cache_size=0)
    client = (
        None
        if a.offline
        else httpx.Client(
            timeout=30, headers={"User-Agent": USER_AGENT}, transport=elevation_transport
        )
    )
    dem = make_dem(a, client)
    try:
        if data is not None:
            print("OSM: " + ", ".join(f"{k} {v}" for k, v in (await apply_osm(conn, data)).items()))
        grid = ElevationGrid(
            client=client,
            limiter=RateLimiter(a.points_per_minute, a.points_per_hour),
            budget=a.budget,
            cache=await load_cache(conn),
            dem=dem,
        )
        fetched = await cache_catchment_cells(conn, grid)
        print(f"elevation cells: {len(grid.cache)} cached, {fetched} fetched this run")
        result = await compute(conn, a.near_lowland_m, a.snap_m)
        print(", ".join(f"{k}: {v}" for k, v in result.items()))
    finally:
        if dem:
            dem.close()
        if client:
            client.close()
        await conn.close()
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    sys.exit(asyncio.run(run(parse_args(argv))))


if __name__ == "__main__":
    main()
