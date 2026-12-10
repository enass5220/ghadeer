"""OSM road import: Overpass parsing, junction splitting, grid elevation, scoring, upsert.

Network is mocked throughout. The database test needs the migrated test PostGIS
(TEST_DATABASE_URL / DATABASE_URL) and is skipped without it.
"""

import json
import math
import os

import httpx
import pytest

from scripts import import_osm_roads as imp
from services.elevation import compute_basin_metrics, haversine_m
from services.osm_roads import (
    MISRATA_BBOX,
    baseline_speed,
    build_overpass_query,
    line_length_m,
    parse_overpass,
    priority,
    road_label,
    split_ways,
)

# A T-junction in Misrata: an east-west primary road (~950 m) and a residential street
# leaving its middle node to the north (~330 m), plus a node-only way for the fallback path.
LON0, LAT0 = 15.0900, 32.3700
DLON_100M = 100 / (111_320 * math.cos(math.radians(LAT0)))
DLAT_100M = 100 / 110_574


def _node(i, lon, lat):
    return {"type": "node", "id": i, "lon": lon, "lat": lat}


NODES = {
    1: (LON0, LAT0),
    2: (LON0 + 4.5 * DLON_100M, LAT0),  # junction
    3: (LON0 + 9.5 * DLON_100M, LAT0),
    4: (LON0 + 4.5 * DLON_100M, LAT0 + 3.3 * DLAT_100M),
}


def _way(way_id, nodes, tags, inline=True):
    el = {"type": "way", "id": way_id, "nodes": nodes, "tags": tags}
    if inline:
        el["geometry"] = [{"lon": NODES[n][0], "lat": NODES[n][1]} for n in nodes]
    return el


FIXTURE = {
    "elements": [
        _way(100, [1, 2, 3], {"highway": "primary", "name": "طريق طرابلس", "maxspeed": "60"}),
        _way(200, [2, 4], {"highway": "residential"}, inline=False),
        *[_node(i, *c) for i, c in NODES.items()],
    ]
}


# --------------------------------------------------------------------------- Overpass


def test_overpass_query_has_bbox_classes_and_access_filter():
    q = build_overpass_query(MISRATA_BBOX, ["primary", "residential"])
    assert "(32.27,14.95,32.43,15.26)" in q
    assert '"^(primary|residential)$"' in q
    assert '["access"!~"^(private|no)$"]' in q
    assert q.endswith("out body geom;")


def test_overpass_query_rejects_bad_bbox():
    with pytest.raises(ValueError):
        build_overpass_query((32.4, 15.0, 32.3, 15.2))


def test_parse_overpass_inline_geometry_and_node_fallback():
    ways = {w.way_id: w for w in parse_overpass(FIXTURE)}
    assert set(ways) == {100, 200}
    assert ways[100].coords[1] == NODES[2]
    assert ways[200].coords == (NODES[2], NODES[4])  # rebuilt from node elements
    assert ways[100].highway == "primary"


def test_parse_overpass_skips_ways_without_two_located_nodes():
    data = {"elements": [{"type": "way", "id": 1, "nodes": [9, 10], "tags": {}}]}
    assert parse_overpass(data) == []


# --------------------------------------------------------------------------- tags


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({"highway": "primary", "maxspeed": "60"}, 60.0),
        ({"highway": "primary", "maxspeed": "50 km/h"}, 50.0),
        ({"highway": "primary", "maxspeed": "30 mph"}, 48.3),
        ({"highway": "primary", "maxspeed": "none"}, 70.0),
        ({"highway": "residential"}, 30.0),
        ({"highway": "busway"}, 40.0),
    ],
)
def test_baseline_speed(tags, expected):
    assert baseline_speed(tags) == expected


def test_road_label_fallbacks():
    assert road_label({"name": "شارع بنغازي", "name:en": "Benghazi St"}) == "شارع بنغازي"
    assert road_label({"name:en": "Benghazi St"}) == "Benghazi St"
    # the Arabic name wins over a non-Arabic local name
    assert road_label({"name": "Benghazi St", "name:ar": "شارع بنغازي"}) == "شارع بنغازي"
    assert road_label({"ref": "N1"}) == "N1"
    assert road_label({"highway": "living_street"}) == "Unnamed living street road"


# --------------------------------------------------------------------------- splitting


def test_split_at_junction_and_cap_length():
    pieces = split_ways(parse_overpass(FIXTURE), max_length_m=250)
    by_way: dict[int, list] = {}
    for p in pieces:
        by_way.setdefault(p.osm_way_id, []).append(p)

    main = by_way[100]
    # 450 m to the junction -> 2 parts, 500 m after it -> 2 parts.
    assert [p.part for p in main] == [0, 1, 2, 3]
    assert all(p.length_m <= 250.5 for p in main)
    assert main[1].coords[-1] == NODES[2] and main[2].coords[0] == NODES[2]
    assert sum(p.length_m for p in main) == pytest.approx(
        line_length_m([NODES[1], NODES[2], NODES[3]]), rel=1e-6
    )
    for a, b in zip(main, main[1:], strict=False):
        assert a.coords[-1] == b.coords[0]  # contiguous
    assert main[0].road_name == "طريق طرابلس" and main[0].baseline_speed_kmh == 60.0

    side = by_way[200]
    assert [p.part for p in side] == [0, 1]
    assert side[0].road_name == "Unnamed residential road"


def test_split_keys_are_stable_between_runs():
    ways = parse_overpass(FIXTURE)
    first = [(p.osm_way_id, p.part, p.coords) for p in split_ways(ways)]
    assert first == [(p.osm_way_id, p.part, p.coords) for p in split_ways(ways)]
    assert len({(w, p) for w, p, _ in first}) == len(first)


def test_loop_way_splits_where_it_meets_itself():
    nodes = {1: (15.0, 32.0), 2: (15.001, 32.0), 3: (15.001, 32.001), 4: (15.0, 32.001)}
    way = {
        "type": "way",
        "id": 7,
        "nodes": [1, 2, 3, 4, 2],
        "tags": {"highway": "residential"},
        "geometry": [{"lon": nodes[n][0], "lat": nodes[n][1]} for n in [1, 2, 3, 4, 2]],
    }
    pieces = split_ways(parse_overpass({"elements": [way]}), max_length_m=1000)
    assert len(pieces) == 2
    assert pieces[0].coords[-1] == nodes[2]


def test_major_roads_sort_first():
    pieces = sorted(split_ways(parse_overpass(FIXTURE)), key=priority, reverse=True)
    assert sorted(pieces, key=priority)[0].highway == "primary"


def test_wkt():
    p = split_ways(parse_overpass(FIXTURE))[0]
    assert p.wkt().startswith("LINESTRING(15.0900000 32.3700000, ")


# --------------------------------------------------------------------------- elevation


class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def test_rate_limiter_waits_out_the_minute_window():
    clock = FakeClock()
    lim = imp.RateLimiter(per_minute=200, per_hour=10_000, clock=clock, sleep=clock.sleep)
    lim.wait_for(100)
    lim.wait_for(100)
    assert clock.slept == []
    lim.wait_for(100)
    assert clock.t == pytest.approx(60.05)


def test_rate_limiter_hour_window():
    clock = FakeClock()
    lim = imp.RateLimiter(per_minute=100, per_hour=200, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        lim.wait_for(100)
    assert clock.t >= 3600


def bowl(lon, lat):
    """Terrain: 20 m everywhere, sinking to 12 m in a 120 m-wide dip around the junction."""
    d = haversine_m((lon, lat), NODES[2])
    return 20.0 - 8.0 * max(0.0, 1 - d / 120)


def open_meteo(elevation_of=bowl, status=200, reason=""):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        lats = [float(v) for v in request.url.params["latitude"].split(",")]
        lons = [float(v) for v in request.url.params["longitude"].split(",")]
        calls.append(len(lats))
        if status != 200:
            return httpx.Response(status, json={"error": True, "reason": reason})
        return httpx.Response(
            200,
            json={"elevation": [elevation_of(lo, la) for lo, la in zip(lons, lats, strict=True)]},
        )

    return httpx.MockTransport(handler), calls


def _grid(transport, budget=10_000, cache=None):
    return imp.ElevationGrid(
        client=httpx.Client(transport=transport),
        limiter=None,
        budget=budget,
        cache=dict(cache or {}),
        retry_sleep=0,
    )


def test_cells_snap_to_the_1_arcsecond_grid():
    a = imp.cell_of((15.09, 32.37))
    assert imp.cell_of((15.09 + 0.0001, 32.37 - 0.0001)) == a  # ~11 m away, same cell
    assert imp.cell_of((15.09, 32.37 + 0.0003)) != a  # ~33 m away: the next cell
    lon, lat = imp.cell_center(a)
    assert abs(lon - 15.09) <= 1 / 7200 and abs(lat - 32.37) <= 1 / 7200


class FakeDem:
    """Stands in for Glo30 in offline tests: heights from a function, every call logged."""

    def __init__(self, elevation_of=bowl):
        self.elevation_of, self.calls = elevation_of, []

    def heights(self, points):
        self.calls.append(len(points))
        return [round(self.elevation_of(lon, lat), 2) for lon, lat in points]


def test_grid_reads_glo30_without_budget_or_open_meteo():
    transport, calls = open_meteo()
    dem = FakeDem()
    grid = imp.ElevationGrid(
        client=httpx.Client(transport=transport), limiter=None, budget=0, dem=dem
    )
    cells = [(116532 + i, 54324) for i in range(250)]
    grid.ensure(cells + cells[:10])
    grid.ensure(cells)  # cached
    assert dem.calls == [250] and calls == [] and grid.sent == 0 and len(grid.new) == 250
    assert grid.exhausted is None


def test_score_pieces_on_glo30_finds_the_dip():
    pieces = split_ways(parse_overpass(FIXTURE))
    grid = imp.ElevationGrid(client=None, limiter=None, budget=0, dem=FakeDem())
    scored = imp.score_pieces(pieces, grid)
    assert all(s.metrics for s in scored)
    near = max(scored, key=lambda s: s.metrics.basin_score)
    assert NODES[2] in (near.piece.coords[0], near.piece.coords[-1])
    assert near.metrics.depression_depth > 3


def test_cache_file_keeps_its_grid(tmp_path, capsys):
    path = tmp_path / "cache.json"
    imp._write_cache_file(path, {(1, 2): 3.25})
    assert imp._read_cache_file(path) == {(1, 2): 3.25}
    path.write_text(json.dumps({"1,2": 3.0}))  # an old 3-arc-second cache file
    assert imp._read_cache_file(path) == {}
    assert "another DEM grid" in capsys.readouterr().out


def test_make_dem_falls_back_to_open_meteo(monkeypatch):
    args = imp.parse_args([])
    assert args.dem == "glo30"
    assert imp.make_dem(args, None) is None  # offline
    args.dem = "open-meteo"
    assert imp.make_dem(args, httpx.Client()) is None

    def no_rasterio(*a, **kw):
        raise ImportError("rasterio")

    monkeypatch.setattr(imp, "Glo30", no_rasterio)
    args.dem = "glo30"
    assert imp.make_dem(args, httpx.Client()) is None


def test_grid_dedupes_and_chunks_requests():
    transport, calls = open_meteo()
    grid = _grid(transport)
    cells = [(38844 + i, 18108) for i in range(150)]
    grid.ensure(cells + cells[:20])
    assert calls == [100, 50]
    grid.ensure(cells)  # all cached now
    assert calls == [100, 50] and grid.sent == 150 and len(grid.new) == 150


def test_grid_stops_at_budget():
    transport, calls = open_meteo()
    grid = _grid(transport, budget=120)
    with pytest.raises(imp.BudgetExhausted):
        grid.ensure([(38844 + i, 18108) for i in range(150)])
    assert calls == [100] and len(grid.cache) == 100 and "budget" in grid.exhausted


def test_grid_stops_on_daily_limit():
    transport, _ = open_meteo(status=429, reason="Daily API request limit exceeded")
    grid = _grid(transport)
    with pytest.raises(imp.BudgetExhausted):
        grid.ensure([(38844, 18108)])
    assert "daily" in grid.exhausted.lower()


def test_score_pieces_finds_the_dip_and_matches_the_formula():
    pieces = split_ways(parse_overpass(FIXTURE))
    transport, calls = open_meteo()
    grid = _grid(transport)
    scored = imp.score_pieces(pieces, grid)
    assert len(calls) == 2  # one bulk pass for road samples, one for the rings
    assert all(s.metrics for s in scored)
    near = max(scored, key=lambda s: s.metrics.basin_score)
    far = min(scored, key=lambda s: s.metrics.basin_score)
    assert NODES[2] in (near.piece.coords[0], near.piece.coords[-1])
    assert near.metrics.depression_depth > 3 and far.metrics.basin_score < 1
    elev = [p["elevation_m"] for p in near.profile]
    assert near.min_elevation == min(elev) and near.max_elevation == max(elev)
    # Same numbers as the backend's own formula.
    samples = imp.sample_line(near.piece.coords)
    elev = [grid.at(pt) for _, pt in samples]
    low = samples[elev.index(min(elev))][1]
    expected = compute_basin_metrics(
        elev, samples[-1][0], [grid.at(pt) for pt in imp.ring_points(low)]
    )
    assert near.metrics == expected


def test_score_pieces_leaves_unfetchable_pieces_unscored():
    pieces = split_ways(parse_overpass(FIXTURE))
    transport, _ = open_meteo()
    scored = imp.score_pieces(pieces, _grid(transport, budget=0))
    assert all(s.metrics is None and s.profile is None for s in scored)


def test_fetch_overpass_falls_back_to_next_endpoint():
    def handler(request):
        if "first" in request.url.host:
            return httpx.Response(504)
        assert "data=" in request.content.decode()
        return httpx.Response(200, json=FIXTURE)

    data = imp.fetch_overpass(
        "q",
        ["https://first.example/api", "https://second.example/api"],
        transport=httpx.MockTransport(handler),
    )
    assert len(data["elements"]) == len(FIXTURE["elements"])


def test_fetch_overpass_retries_rounds_then_gives_up():
    calls, pauses = [], []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(200, text="<html>rate limited</html>")

    with pytest.raises(RuntimeError, match="every Overpass endpoint failed"):
        imp.fetch_overpass(
            "q",
            ["https://a.example/api", "https://b.example/api"],
            transport=httpx.MockTransport(handler),
            rounds=3,
            sleep=pauses.append,
        )
    assert len(calls) == 6 and pauses == [30, 60]


def test_dry_run_end_to_end(tmp_path, monkeypatch, capsys):
    transport, _ = open_meteo()
    real_client = httpx.Client
    monkeypatch.setattr(imp.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    src = tmp_path / "overpass.json"
    src.write_text(json.dumps(FIXTURE), encoding="utf-8")
    out, cache = tmp_path / "out.geojson", tmp_path / "cache.json"
    args = imp.parse_args(
        [
            "--no-db",
            "--overpass-file",
            str(src),
            "--geojson",
            str(out),
            "--elevation-cache-file",
            str(cache),
            "--points-per-minute",
            "600",
            "--dem",
            "open-meteo",
        ]
    )
    assert imp.asyncio.run(imp.run(args)) == 0
    features = json.loads(out.read_text())["features"]
    assert len(features) == 6
    assert all(f["properties"]["basin_risk_score"] is not None for f in features)
    assert "segments: 6, scored: 6" in capsys.readouterr().out
    # Second run, offline, scores everything from the cache file alone.
    args.offline = True
    assert imp.asyncio.run(imp.run(args)) == 0
    assert "scored: 6, unscored: 0" in capsys.readouterr().out


def test_prune_needs_a_full_run():
    with pytest.raises(SystemExit):
        imp.parse_args(["--prune", "--limit", "5"])


# --------------------------------------------------------------------------- database


@pytest.fixture
async def pg():
    asyncpg = pytest.importorskip("asyncpg")
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("no test database")
    try:
        conn = await asyncpg.connect(imp.to_asyncpg_dsn(url), timeout=5)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostGIS test database unreachable: {exc}")
    tx = conn.transaction()
    await tx.start()
    try:
        yield conn
    finally:
        await tx.rollback()
        await conn.close()


async def test_upsert_is_idempotent_and_replaces_placeholders(pg):
    if not await pg.fetchval(
        "SELECT 1 FROM information_schema.columns WHERE table_name = 'road_segments' "
        "AND column_name = 'osm_way_id'"
    ):
        pytest.skip("migration 005 not applied")
    pieces = split_ways(parse_overpass(FIXTURE))
    transport, _ = open_meteo()
    scored = imp.score_pieces(pieces, _grid(transport))

    seed_count = await pg.fetchval("SELECT count(*) FROM road_segments WHERE osm_way_id IS NULL")
    await imp.upsert(pg, scored)
    await imp.upsert(pg, scored)
    assert await pg.fetchval("SELECT count(*) FROM road_segments WHERE osm_way_id IS NOT NULL") == 6

    top = max(scored, key=lambda s: s.metrics.basin_score)
    row = await pg.fetchrow(
        "SELECT segment_id, basin_risk_score::float AS b, jsonb_array_length(elevation_profile) "
        "AS n, ST_NPoints(geom) AS pts FROM road_segments WHERE osm_way_id=$1 AND osm_part=$2",
        top.piece.osm_way_id,
        top.piece.part,
    )
    assert row["b"] == pytest.approx(top.metrics.basin_score)
    assert row["n"] == len(top.profile) and row["pts"] == len(top.piece.coords)

    # The scheduler's AI probability survives a re-import, and an unscored re-run keeps
    # the terrain values of a road that has not moved.
    await pg.execute(
        "UPDATE road_segments SET ai_flood_probability = 0.5 WHERE segment_id=$1", row["segment_id"]
    )
    await imp.upsert(pg, [imp.Scored(top.piece)])
    after = await pg.fetchrow(
        "SELECT ai_flood_probability::float AS p, basin_risk_score::float AS b "
        "FROM road_segments WHERE segment_id=$1",
        row["segment_id"],
    )
    assert after["p"] == 0.5 and after["b"] == pytest.approx(top.metrics.basin_score)

    # A report orphaned by deleting the placeholders is relinked to the new road nearby.
    await pg.execute(
        "INSERT INTO flood_reports (geom, severity_level, source_type) "
        "VALUES (ST_SetSRID(ST_MakePoint($1, $2), 4326), 2, 'crowd_report')",
        NODES[2][0],
        NODES[2][1] + 0.0001,
    )
    counts = await imp.finish(
        pg, [(p.osm_way_id, p.part) for p in pieces[:-1]], replace=True, prune=True, snap_m=50
    )
    assert counts["placeholders_deleted"] == seed_count
    assert counts["stale_osm_deleted"] == 1
    assert counts["reports_relinked"] >= 1
    assert await pg.fetchval("SELECT count(*) FROM road_segments") == 5

    # Elevation cache round-trip.
    await imp.save_cells(pg, {(1, 2): 3.5})
    assert (await imp.load_cache(pg))[(1, 2)] == 3.5
