"""Free terrain, drainage and coastal features for road segments.

Pure parsing and formulas (no network, no database) plus the PostGIS statements that apply
them; backend/scripts/enrich_terrain.py runs the whole enrichment.

From OpenStreetMap (Overpass, free):
  * road tags -> highway_type, surface_type (normalised), is_underpass_or_ford
    (tunnel=yes/building_passage or layer < 0: the road dips under something; ford=yes or
    ford=stepping_stones: it crosses a wadi at road level). Ford nodes on a road count too.
  * natural=coastline -> 'coastline' lines.
  * sabkha (salt flats) -> 'sabkha': wetland=saltmarsh/tidalflat/saltern, landuse=salt_pond,
    or a wetland named sabkha/sebkha/سبخة.
  * other natural=wetland -> 'wetland'; landuse=basin or water=basin -> 'lowland_basin'.

Computed in PostGIS:
  * distance_to_coast_km = ST_Distance(segment::geography, coastline::geography) / 1000 to the
    nearest coastline (NULL until coastline data is loaded).
  * near_lowland_or_sabkha: the segment is within NEAR_LOWLAND_M (500 m) of a sabkha,
    wetland or lowland basin polygon (touching counts).
  * upstream_catchment_score: how much higher ground slopes toward the segment's lowest
    point. Over the DEM cells (Copernicus GLO-30, cached in elevation_cells)
    within CATCHMENT_RADIUS_M (250 m) of the low point:

        inflow = mean over cells of  max(cell_elevation - low_elevation, 0) / max(distance, 15 m)
        score  = clamp(100 * inflow / CATCHMENT_FULL_SLOPE, 0, 100)

    i.e. the average slope from the surrounding ground down to the low point, with lower
    cells counting as 0. A 2% average inflow slope (CATCHMENT_FULL_SLOPE) scores 100; flat
    ground scores 0. Fewer than CATCHMENT_MIN_CELLS cached cells -> 0 (not enough data).
    The same formula in Python is `catchment_score`, for tests.
"""

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from services.elevation import EARTH_RADIUS_M, GRID_PER_DEGREE, LonLat, haversine_m

NEAR_LOWLAND_M = 500.0
CATCHMENT_RADIUS_M = 250.0
CATCHMENT_MIN_DISTANCE_M = 15.0  # half a DEM cell: the low point's own cell is not a cliff
CATCHMENT_FULL_SLOPE = 0.02
CATCHMENT_MIN_CELLS = 50  # of ~240 GLO-30 cells within 250 m
# Grid cells to scan around a low point for CATCHMENT_SQL (lon cells shrink with latitude;
# 33 degrees covers Misrata).
CATCHMENT_SPAN_LAT = math.ceil(math.degrees(CATCHMENT_RADIUS_M / EARTH_RADIUS_M) * GRID_PER_DEGREE)
CATCHMENT_SPAN_LON = math.ceil(CATCHMENT_SPAN_LAT / math.cos(math.radians(33)))
FORD_NODE_SNAP_M = 15.0
# Sabkha and the coast often lie just outside the road bbox: look a little wider.
FEATURE_BBOX_MARGIN_DEG = 0.05

FEATURE_TYPES = ("coastline", "sabkha", "wetland", "lowland_basin")

_SURFACES: dict[str, str] = {
    "asphalt": "asphalt",
    "chipseal": "asphalt",
    "concrete": "concrete",
    "concrete:plates": "concrete",
    "concrete:lanes": "concrete",
    "paved": "paved",
    "paving_stones": "paved",
    "sett": "paved",
    "cobblestone": "paved",
    "unhewn_cobblestone": "paved",
    "metal": "paved",
    "wood": "paved",
    "unpaved": "unpaved",
    "compacted": "unpaved",
    "dirt": "unpaved",
    "earth": "unpaved",
    "ground": "unpaved",
    "mud": "unpaved",
    "grass": "unpaved",
    "gravel": "gravel",
    "fine_gravel": "gravel",
    "pebblestone": "gravel",
    "rock": "gravel",
    "sand": "sand",
}
_SABKHA_WETLANDS = {"saltmarsh", "tidalflat", "saltern", "salt_marsh"}
_SABKHA_NAME = re.compile(r"sabkh|sebkh|sabk?ha|سبخ", re.IGNORECASE)


# --------------------------------------------------------------------------- road tags


@dataclass(frozen=True)
class RoadAttributes:
    highway_type: str | None
    surface_type: str | None
    is_underpass_or_ford: bool


def normalise_surface(value: str | None) -> str | None:
    """OSM surface -> asphalt, concrete, paved, unpaved, gravel, sand (or the raw value)."""
    if not value:
        return None
    v = value.strip().lower().split(";")[0]
    if not v:
        return None
    return _SURFACES.get(v, v[:64])


def _layer(tags: dict[str, str]) -> float:
    try:
        return float(tags.get("layer", "0").split(";")[0])
    except ValueError:
        return 0.0


def is_underpass(tags: dict[str, str]) -> bool:
    tunnel = tags.get("tunnel", "no").lower()
    return tunnel in {"yes", "building_passage", "covered"} or _layer(tags) < 0


def is_ford(tags: dict[str, str]) -> bool:
    return tags.get("ford", "no").lower() in {"yes", "stepping_stones"}


def road_attributes(tags: dict[str, str]) -> RoadAttributes:
    highway = (tags.get("highway") or "").strip().lower() or None
    return RoadAttributes(
        highway_type=highway[:64] if highway else None,
        surface_type=normalise_surface(tags.get("surface")),
        is_underpass_or_ford=is_underpass(tags) or is_ford(tags),
    )


# --------------------------------------------------------------------------- Overpass


def expand_bbox(
    bbox: Sequence[float], margin: float = FEATURE_BBOX_MARGIN_DEG
) -> tuple[float, float, float, float]:
    s, w, n, e = bbox
    return tuple(round(v, 6) for v in (s - margin, w - margin, n + margin, e + margin))


def build_enrichment_query(
    road_bbox: Sequence[float],
    highways: Iterable[str],
    feature_margin_deg: float = FEATURE_BBOX_MARGIN_DEG,
    timeout_s: int = 180,
) -> str:
    """Overpass QL: road tags (ways in road_bbox, tags only), ford nodes, and coastline /
    sabkha / wetland / basin features (with geometry) in a slightly wider box."""
    s, w, n, e = road_bbox
    if not (s < n and w < e):
        raise ValueError("bbox must be (south, west, north, east) with south<north, west<east")
    rb = f"({s},{w},{n},{e})"
    fs, fw, fn, fe = expand_bbox(road_bbox, feature_margin_deg)
    fb = f"({fs},{fw},{fn},{fe})"
    classes = "|".join(re.escape(h) for h in highways)
    return (
        f"[out:json][timeout:{timeout_s}];"
        f'way["highway"~"^({classes})$"]{rb};out tags;'
        f'node["ford"~"^(yes|stepping_stones)$"]{rb};out;'
        "("
        f'way["natural"="coastline"]{fb};'
        f'way["natural"="wetland"]{fb};relation["natural"="wetland"]{fb};'
        f'way["wetland"]{fb};'
        f'way["landuse"="salt_pond"]{fb};relation["landuse"="salt_pond"]{fb};'
        f'way["landuse"="basin"]{fb};relation["landuse"="basin"]{fb};'
        f'way["water"="basin"]{fb};'
        ");out geom;"
    )


@dataclass(frozen=True)
class CoastalFeature:
    feature_type: str
    name: str | None
    osm_ref: str
    wkt: str


@dataclass
class EnrichmentData:
    road_tags: dict[int, RoadAttributes]  # osm_way_id -> attributes
    ford_nodes: list[LonLat]
    features: list[CoastalFeature]


def classify_feature(tags: dict[str, str]) -> str | None:
    natural = tags.get("natural", "")
    wetland = tags.get("wetland", "")
    landuse = tags.get("landuse", "")
    name = " ".join(tags.get(k, "") for k in ("name", "name:ar", "name:en"))
    if natural == "coastline":
        return "coastline"
    if wetland in _SABKHA_WETLANDS or landuse == "salt_pond":
        return "sabkha"
    if (natural == "wetland" or wetland) and _SABKHA_NAME.search(name):
        return "sabkha"
    if natural == "wetland" or wetland:
        return "wetland"
    if landuse == "basin" or tags.get("water") == "basin":
        return "lowland_basin"
    return None


def _coords(geometry: Sequence[dict | None] | None) -> list[LonLat]:
    return [(float(g["lon"]), float(g["lat"])) for g in geometry or [] if g]


def _ring_wkt(ring: Sequence[LonLat]) -> str:
    return "(" + ", ".join(f"{x:.7f} {y:.7f}" for x, y in ring) + ")"


def _closed(coords: Sequence[LonLat]) -> bool:
    return len(coords) >= 4 and coords[0] == coords[-1]


def join_rings(lines: Sequence[Sequence[LonLat]]) -> list[list[LonLat]]:
    """Join open member ways end to end into closed rings (as multipolygon relations are
    drawn). Pieces that never close are dropped."""
    pending = [list(line) for line in lines if len(line) >= 2]
    rings: list[list[LonLat]] = []
    while pending:
        ring = pending.pop(0)
        grew = True
        while not _closed(ring) and grew:
            grew = False
            for i, piece in enumerate(pending):
                if piece[0] == ring[-1]:
                    ring += piece[1:]
                elif piece[-1] == ring[-1]:
                    ring += piece[-2::-1]
                elif piece[-1] == ring[0]:
                    ring = piece[:-1] + ring
                elif piece[0] == ring[0]:
                    ring = piece[:0:-1] + ring
                else:
                    continue
                pending.pop(i)
                grew = True
                break
        if _closed(ring):
            rings.append(ring)
    return rings


def feature_wkt(element: dict, feature_type: str) -> str | None:
    """WKT for a way or multipolygon relation from Overpass `out geom`. Coastline stays a
    line; a closed area way becomes a polygon; a relation's outer rings a multipolygon
    (holes are ignored: a wetland's islands do not matter at 500 m)."""
    if element.get("type") == "way":
        coords = _coords(element.get("geometry"))
        if len(coords) < 2:
            return None
        if feature_type != "coastline" and _closed(coords):
            return f"POLYGON({_ring_wkt(coords)})"
        return "LINESTRING" + _ring_wkt(coords)
    if element.get("type") == "relation":
        outers = [
            _coords(m.get("geometry"))
            for m in element.get("members", [])
            if m.get("type") == "way" and m.get("role", "outer") in ("outer", "")
        ]
        rings = join_rings(outers)
        if not rings:
            return None
        return "MULTIPOLYGON(" + ", ".join(f"({_ring_wkt(r)})" for r in rings) + ")"
    return None


def parse_enrichment(data: dict) -> EnrichmentData:
    road_tags: dict[int, RoadAttributes] = {}
    fords: list[LonLat] = []
    features: list[CoastalFeature] = []
    for el in data.get("elements", []):
        tags = {str(k): str(v) for k, v in (el.get("tags") or {}).items()}
        kind = el.get("type")
        if kind == "node":
            if is_ford(tags) and "lat" in el:
                fords.append((float(el["lon"]), float(el["lat"])))
            continue
        feature_type = classify_feature(tags)
        if feature_type:
            wkt = feature_wkt(el, feature_type)
            if wkt:
                name = (tags.get("name") or tags.get("name:en") or "").strip()[:255] or None
                features.append(CoastalFeature(feature_type, name, f"{kind}/{el['id']}", wkt))
            continue
        if kind == "way" and "highway" in tags:
            road_tags[int(el["id"])] = road_attributes(tags)
    return EnrichmentData(road_tags, fords, features)


# --------------------------------------------------------------------------- catchment


def catchment_score(
    low_elevation: float,
    cells: Iterable[tuple[float, float]],
    full_slope: float = CATCHMENT_FULL_SLOPE,
    min_distance_m: float = CATCHMENT_MIN_DISTANCE_M,
    min_cells: int = CATCHMENT_MIN_CELLS,
) -> float:
    """Upstream catchment score, 0-100, from (distance_m, elevation_m) of the DEM cells
    around a segment's low point (see the module docstring). Same as CATCHMENT_SQL."""
    cells = list(cells)
    if len(cells) < min_cells:
        return 0.0
    inflow = sum(max(e - low_elevation, 0.0) / max(d, min_distance_m) for d, e in cells) / len(
        cells
    )
    return round(min(100.0, max(0.0, 100.0 * inflow / full_slope)), 2)


def cells_within(point: LonLat, radius_m: float = CATCHMENT_RADIUS_M) -> list[tuple[int, int]]:
    """DEM grid cells (lat_idx, lon_idx) whose centres lie within radius_m of point."""
    lon, lat = point
    span_lat = math.ceil(math.degrees(radius_m / EARTH_RADIUS_M) * GRID_PER_DEGREE) + 1
    span_lon = math.ceil(span_lat / max(math.cos(math.radians(lat)), 0.1)) + 1
    ci, cj = round(lat * GRID_PER_DEGREE), round(lon * GRID_PER_DEGREE)
    out = []
    for i in range(ci - span_lat, ci + span_lat + 1):
        for j in range(cj - span_lon, cj + span_lon + 1):
            if haversine_m(point, (j / GRID_PER_DEGREE, i / GRID_PER_DEGREE)) <= radius_m:
                out.append((i, j))
    return out


# --------------------------------------------------------------------------- PostGIS
# asyncpg ($n) statements, run by scripts/enrich_terrain.py.

UPSERT_FEATURE_SQL = """
INSERT INTO coastal_features (feature_type, name, osm_ref, geom, imported_at)
VALUES ($1, $2, $3, ST_MakeValid(ST_GeomFromText($4, 4326)), NOW())
ON CONFLICT (osm_ref) DO UPDATE SET
    feature_type = EXCLUDED.feature_type, name = EXCLUDED.name,
    geom = EXCLUDED.geom, imported_at = EXCLUDED.imported_at
"""

ROAD_TAGS_SQL = """
UPDATE road_segments s SET
    highway_type = COALESCE(t.highway_type, s.highway_type),
    highway = COALESCE(s.highway, LEFT(t.highway_type, 32)),
    surface_type = t.surface_type,
    is_underpass_or_ford = t.underpass
FROM unnest($1::bigint[], $2::text[], $3::text[], $4::boolean[])
     AS t(way_id, highway_type, surface_type, underpass)
WHERE s.osm_way_id = t.way_id
"""

# A ford node on (or within a few metres of) the road marks the segment as a ford.
FORD_NODES_SQL = """
UPDATE road_segments s SET is_underpass_or_ford = TRUE
FROM (SELECT ST_SetSRID(ST_MakePoint(x, y), 4326) AS g
      FROM unnest($1::float8[], $2::float8[]) AS f(x, y)) f
WHERE NOT s.is_underpass_or_ford
  AND ST_DWithin(s.geom::geography, f.g::geography, $3)
"""

# Hand-made rows (no OSM way) take their class from the old highway column.
HIGHWAY_FALLBACK_SQL = """
UPDATE road_segments SET highway_type = highway
WHERE highway_type IS NULL AND highway IS NOT NULL
"""

COAST_SQL = """
UPDATE road_segments s SET distance_to_coast_km = (
    SELECT ROUND((MIN(ST_Distance(s.geom::geography, c.geom::geography)) / 1000.0)::numeric, 3)
    FROM coastal_features c WHERE c.feature_type = 'coastline')
"""

LOWLAND_SQL = """
UPDATE road_segments s SET near_lowland_or_sabkha = EXISTS (
    SELECT 1 FROM coastal_features c
    WHERE c.feature_type IN ('sabkha', 'wetland', 'lowland_basin')
      AND ST_DWithin(c.geom::geography, s.geom::geography, $1))
"""

# Each segment's lowest elevation sample, located on the line.
LOW_POINTS_SQL = """
SELECT s.segment_id, (lp.p->>'elevation_m')::float AS low_e,
       ST_X(pt) AS lon, ST_Y(pt) AS lat
FROM road_segments s
CROSS JOIN LATERAL (
    SELECT p FROM jsonb_array_elements(s.elevation_profile) p
    ORDER BY (p->>'elevation_m')::float, (p->>'dist_m')::float LIMIT 1
) lp
CROSS JOIN LATERAL (
    SELECT ST_LineInterpolatePoint(s.geom, LEAST(1, GREATEST(0,
        (lp.p->>'dist_m')::float / NULLIF(ST_Length(s.geom::geography), 0)))) AS pt
) l
WHERE jsonb_typeof(s.elevation_profile) = 'array' AND jsonb_array_length(s.elevation_profile) > 0
"""

# The catchment formula over cached DEM cells (the module docstring; catchment_score).
# $1 radius m, $2 min distance m, $3 full slope, $4 min cells, $5 grid cells per degree.
CATCHMENT_SQL = f"""
WITH low AS ({LOW_POINTS_SQL}),
cells AS (
    SELECT l.segment_id, l.low_e, c.elevation_m,
           ST_Distance(ST_SetSRID(ST_MakePoint(l.lon, l.lat), 4326)::geography,
                       ST_SetSRID(ST_MakePoint(c.lon_idx::float8 / $5, c.lat_idx::float8 / $5),
                                  4326)::geography) AS d
    FROM low l
    JOIN elevation_cells c
      ON c.lat_idx BETWEEN round(l.lat * $5)::int - {CATCHMENT_SPAN_LAT}
                       AND round(l.lat * $5)::int + {CATCHMENT_SPAN_LAT}
     AND c.lon_idx BETWEEN round(l.lon * $5)::int - {CATCHMENT_SPAN_LON}
                       AND round(l.lon * $5)::int + {CATCHMENT_SPAN_LON}
),
agg AS (
    SELECT segment_id, COUNT(*) AS n,
           AVG(GREATEST(elevation_m - low_e, 0) / GREATEST(d, $2)) AS inflow
    FROM cells WHERE d <= $1
    GROUP BY segment_id
)
UPDATE road_segments s SET upstream_catchment_score = CASE
    WHEN a.n >= $4 THEN LEAST(100, GREATEST(0, ROUND((100 * a.inflow / $3)::numeric, 2)))
    ELSE 0 END
FROM agg a WHERE s.segment_id = a.segment_id
"""

STAMP_SQL = "UPDATE road_segments SET terrain_enriched_at = NOW()"

RESNAP_SPOTS_SQL = """
UPDATE known_flood_spots k SET segment_id = (
    SELECT s.segment_id FROM road_segments s
    WHERE ST_DWithin(s.geom::geography, k.geom::geography, $1)
    ORDER BY s.geom::geography <-> k.geom::geography
    LIMIT 1), updated_at = NOW()
WHERE k.segment_id IS NULL
  AND EXISTS (SELECT 1 FROM road_segments s
              WHERE ST_DWithin(s.geom::geography, k.geom::geography, $1))
"""
