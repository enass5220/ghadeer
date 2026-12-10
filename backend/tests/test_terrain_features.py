"""Terrain, drainage and coastal features: OSM parsing, the catchment formula, and the PostGIS
enrichment run offline against a saved Overpass fixture and a fake Open-Meteo."""

import json
import math
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from scripts import enrich_terrain
from scripts.import_osm_roads import ElevationGrid, RateLimiter, cell_center
from services import terrain_features as tf
from services.elevation import haversine_m
from services.osm_roads import OsmWay, split_ways

FIXTURE = Path(__file__).parent / "fixtures" / "overpass_terrain.json"


def _data() -> tf.EnrichmentData:
    return tf.parse_enrichment(json.loads(FIXTURE.read_text(encoding="utf-8")))


# --------------------------------------------------------------------------- pure


def test_road_tags():
    a = tf.road_attributes({"highway": "residential", "surface": "Sand", "tunnel": "yes"})
    assert a == tf.RoadAttributes("residential", "sand", True)
    assert tf.road_attributes({"highway": "secondary", "layer": "-1"}).is_underpass_or_ford
    assert tf.road_attributes({"highway": "track", "ford": "stepping_stones"}).is_underpass_or_ford
    assert not tf.road_attributes(
        {"highway": "primary", "layer": "1", "bridge": "yes"}
    ).is_underpass_or_ford
    assert tf.normalise_surface("concrete:plates") == "concrete"
    assert tf.normalise_surface("paving_stones") == "paved"
    assert tf.normalise_surface("compacted") == "unpaved"
    assert tf.normalise_surface("fine_gravel") == "gravel"
    assert tf.normalise_surface(None) is None
    assert tf.normalise_surface("woodchips") == "woodchips"


def test_import_pieces_carry_surface_and_underpass():
    way = OsmWay(1, (1, 2), ((15.0, 32.3), (15.001, 32.3)), {"highway": "primary", "tunnel": "yes"})
    [piece] = split_ways([way])
    assert piece.is_underpass_or_ford and piece.surface_type is None


def test_parse_fixture():
    d = _data()
    assert set(d.road_tags) == {9001, 9002, 9003, 9004, 9005}
    assert d.road_tags[9002] == tf.RoadAttributes("residential", "sand", True)
    assert d.road_tags[9003].surface_type == "concrete" and d.road_tags[9003].is_underpass_or_ford
    assert d.road_tags[9004].is_underpass_or_ford
    assert not d.road_tags[9001].is_underpass_or_ford
    assert d.ford_nodes == [(15.0326, 32.3943)]
    kinds = {f.osm_ref: f.feature_type for f in d.features}
    assert kinds == {
        "way/8001": "coastline",
        "way/8002": "sabkha",  # wetland=saltmarsh
        "way/8003": "lowland_basin",
        "way/8004": "wetland",
        "way/8005": "sabkha",  # named سبخة
        "relation/7001": "sabkha",  # landuse=salt_pond
    }
    wkt = {f.osm_ref: f.wkt for f in d.features}
    assert wkt["way/8001"].startswith("LINESTRING(")
    assert wkt["way/8002"].startswith("POLYGON((")
    # two open member ways (one drawn backwards) join into one closed outer ring
    assert (
        wkt["relation/7001"].startswith("MULTIPOLYGON(((") and wkt["relation/7001"].count("((") == 1
    )


def test_join_rings_drops_pieces_that_never_close():
    a = [(0.0, 0.0), (1.0, 0.0)]
    b = [(1.0, 0.0), (1.0, 1.0)]
    c = [(0.0, 0.0), (1.0, 1.0)]
    [ring] = tf.join_rings([a, b, c])
    assert ring[0] == ring[-1] and len(ring) == 4
    assert tf.join_rings([a, b]) == []


def test_query_mentions_every_feature():
    q = tf.build_enrichment_query((32.27, 14.95, 32.43, 15.26), ["primary", "residential"])
    for needle in (
        '"natural"="coastline"',
        '"natural"="wetland"',
        '"landuse"="salt_pond"',
        '"landuse"="basin"',
        '"ford"~',
        "out tags;",
        "out geom;",
        "(32.22,14.9,32.48,15.31)",  # features looked up 0.05 deg wider
    ):
        assert needle in q
    with pytest.raises(ValueError):
        tf.build_enrichment_query((32.4, 15.0, 32.3, 15.2), ["primary"])


def test_catchment_score():
    n = tf.CATCHMENT_MIN_CELLS
    # flat ground: nothing drains to the road
    assert tf.catchment_score(10.0, [(100.0, 10.0)] * n) == 0.0
    # every cell 2 m higher at 100 m: a 2% inflow slope saturates the score
    assert tf.catchment_score(10.0, [(100.0, 12.0)] * n) == 100.0
    # half the cells 1 m higher at 100 m, half lower: mean inflow 0.5% -> 25
    cells = [(100.0, 11.0)] * n + [(100.0, 8.0)] * n
    assert tf.catchment_score(10.0, cells) == 25.0
    # the low point's own cell is not a cliff: distance floored at 15 m
    assert tf.catchment_score(10.0, [(1.0, 10.15)] * n) == 50.0
    assert tf.catchment_score(10.0, [(100.0, 12.0)] * (n - 1)) == 0.0  # too few cells


def test_cells_within_radius():
    pt = (15.08, 32.37)
    cells = tf.cells_within(pt, 250)
    assert 200 <= len(cells) <= 280  # ~30 m cells in a 250 m disc
    assert all(haversine_m(pt, cell_center(c)) <= 250 for c in cells)


# --------------------------------------------------------------------------- PostGIS

LOW = (15.0910, 32.3774)  # low point of the test road inside the fixture's basin


def _bowl_elevation(lon: float, lat: float) -> float:
    """5 m at LOW, rising 1 m per 50 m away from it."""
    return 5.0 + haversine_m(LOW, (lon, lat)) / 50.0


def _fake_open_meteo(request: httpx.Request) -> httpx.Response:
    lats = [float(v) for v in request.url.params["latitude"].split(",")]
    lons = [float(v) for v in request.url.params["longitude"].split(",")]
    return httpx.Response(
        200, json={"elevation": [_bowl_elevation(x, y) for x, y in zip(lons, lats, strict=True)]}
    )


async def _apg(session):
    """The asyncpg connection under the test session, inside its rolled-back transaction."""
    conn = await session.connection()
    return (await conn.get_raw_connection()).driver_connection


async def _road(session, way_id: int, wkt: str, profile: list | None = None) -> int:
    return (
        await session.execute(
            text(
                "INSERT INTO road_segments (road_name, geom, osm_way_id, osm_part, highway, "
                "elevation_profile) VALUES (:n, ST_GeomFromText(:wkt, 4326), :w, 0, NULL, "
                "CAST(:p AS jsonb)) RETURNING segment_id"
            ),
            {
                "n": f"way {way_id}",
                "wkt": wkt,
                "w": way_id,
                "p": json.dumps(profile) if profile else None,
            },
        )
    ).scalar_one()


async def test_enrichment_offline(db_session):
    ford = await _road(db_session, 9004, "LINESTRING(15.0310 32.3943, 15.0340 32.3943)")
    inland = await _road(db_session, 9001, "LINESTRING(15.1500 32.3000, 15.1520 32.3000)")
    tunnel = await _road(db_session, 9002, "LINESTRING(15.1200 32.3500, 15.1210 32.3500)")
    basin = await _road(
        db_session,
        9005,
        "LINESTRING(15.0900 32.3774, 15.0920 32.3774)",
        [
            {"dist_m": 0, "elevation_m": 6.0},
            {"dist_m": 94, "elevation_m": 5.0},
            {"dist_m": 188, "elevation_m": 6.0},
        ],
    )
    conn = await _apg(db_session)
    counts = await enrich_terrain.apply_osm(conn, _data())
    assert counts["features"] == 6 and counts["road_ways"] == 4 and counts["ford_segments"] == 0

    grid = ElevationGrid(
        client=httpx.Client(transport=httpx.MockTransport(_fake_open_meteo)),
        limiter=RateLimiter(100_000, 100_000),
        budget=50_000,
        cache={},
    )
    assert await enrich_terrain.cache_catchment_cells(conn, grid) > 0
    result = await enrich_terrain.compute(conn, tf.NEAR_LOWLAND_M, 50.0)
    assert result["with_coast"] >= 4

    rows = {
        r.segment_id: r
        for r in (
            await db_session.execute(
                text(
                    "SELECT segment_id, highway_type, surface_type, is_underpass_or_ford, "
                    "distance_to_coast_km::float AS coast, near_lowland_or_sabkha, "
                    "upstream_catchment_score::float AS catchment, terrain_enriched_at "
                    "FROM road_segments WHERE segment_id = ANY(:ids)"
                ),
                {"ids": [ford, inland, tunnel, basin]},
            )
        )
    }
    assert rows[ford].highway_type == "unclassified" and rows[ford].surface_type == "unpaved"
    assert rows[ford].is_underpass_or_ford and rows[ford].near_lowland_or_sabkha  # sabkha 190 m
    assert rows[tunnel].is_underpass_or_ford and rows[tunnel].surface_type == "sand"
    assert not rows[inland].is_underpass_or_ford and not rows[inland].near_lowland_or_sabkha
    assert rows[basin].near_lowland_or_sabkha and rows[basin].highway_type == "tertiary"
    # coastline passes (15.10, 32.392): the basin road is ~1.6 km from it, the inland one ~10 km
    assert 1.0 < rows[basin].coast < 2.5
    assert rows[inland].coast > rows[basin].coast + 5
    assert all(r.terrain_enriched_at is not None for r in rows.values())

    # Catchment in PostGIS matches the Python formula on the same cached cells.
    cells = (await conn.fetch("SELECT lat_idx, lon_idx, elevation_m FROM elevation_cells")) or []
    near = [
        (haversine_m(LOW, cell_center((c["lat_idx"], c["lon_idx"]))), c["elevation_m"])
        for c in cells
    ]
    near = [(d, e) for d, e in near if d <= tf.CATCHMENT_RADIUS_M]
    expected = tf.catchment_score(5.0, near)
    assert rows[basin].catchment == pytest.approx(expected, abs=1.5)
    # in the bowl, every cell slopes 2% toward the low point: close to the full score
    assert rows[basin].catchment > 70
    assert rows[inland].catchment == 0  # no elevation profile: not scored

    # A known spot whose road was deleted finds the nearest road again.
    await conn.execute(
        "INSERT INTO known_flood_spots (geom) VALUES (ST_SetSRID(ST_MakePoint($1, $2), 4326))",
        15.0911,
        32.37742,
    )
    result = await enrich_terrain.compute(conn, tf.NEAR_LOWLAND_M, 50.0)
    assert result["known_spots_relinked"] == 1


async def test_ford_nodes_mark_the_road(db_session):
    seg = await _road(db_session, 123456, "LINESTRING(15.0310 32.3943, 15.0340 32.3943)")
    conn = await _apg(db_session)
    data = tf.EnrichmentData(road_tags={}, ford_nodes=[(15.0326, 32.3944)], features=[])
    counts = await enrich_terrain.apply_osm(conn, data)
    assert counts["ford_segments"] >= 1
    flag = (
        await db_session.execute(
            text("SELECT is_underpass_or_ford FROM road_segments WHERE segment_id = :s"),
            {"s": seg},
        )
    ).scalar_one()
    assert flag is True


async def test_offline_without_cache_scores_nothing_and_does_not_fail(db_session):
    conn = await _apg(db_session)
    await conn.execute("DELETE FROM elevation_cells")
    grid = ElevationGrid(client=None, limiter=None, budget=0, cache={})
    assert await enrich_terrain.cache_catchment_cells(conn, grid) == 0
    await enrich_terrain.compute(conn, tf.NEAR_LOWLAND_M, 50.0)
    n = await conn.fetchval("SELECT COUNT(*) FROM road_segments WHERE upstream_catchment_score > 0")
    assert n == 0


def test_bowl_fixture_is_sane():
    assert _bowl_elevation(*LOW) == 5.0
    assert math.isclose(_bowl_elevation(LOW[0], LOW[1] + 0.0009), 5.0 + 100 / 50, rel_tol=0.01)
