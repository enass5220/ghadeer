"""Turn OpenStreetMap drivable roads into FloodGuard road segments.

Pure functions only (no network, no database), so the importer's logic is unit-testable:

* ``build_overpass_query``: the Overpass QL that fetches drivable ways in a bounding box.
* ``parse_overpass``: Overpass JSON -> ``OsmWay`` records.
* ``split_ways``: split every way at junctions (nodes shared with another way), then cut
  long pieces into equal parts no longer than ``max_length_m``. Each piece is keyed by
  ``(osm_way_id, part)``, which stays stable between runs while the way is unchanged in OSM,
  so re-running the import updates rows in place instead of duplicating them.
* ``baseline_speed`` / ``road_label``: column values derived from OSM tags (surface and
  underpass/ford come from ``services.terrain_features.road_attributes``).
"""

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from services.elevation import LonLat, haversine_m
from services.terrain_features import road_attributes

# Misrata, Libya: the city, the port at Qasr Ahmed and the coastal highway approaches.
# (south, west, north, east)
MISRATA_BBOX: tuple[float, float, float, float] = (32.27, 14.95, 32.43, 15.26)

# Most important first: the importer scores in this order, so a run cut short by the
# elevation API's daily limit has already covered the main roads.
DRIVABLE_HIGHWAYS: tuple[str, ...] = (
    "motorway",
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "motorway_link",
    "trunk_link",
    "primary_link",
    "secondary_link",
    "tertiary_link",
    "unclassified",
    "residential",
    "living_street",
)

# km/h, used when a way has no usable maxspeed tag. Urban Libyan defaults, kept modest.
DEFAULT_SPEED_KMH: dict[str, float] = {
    "motorway": 100.0,
    "trunk": 80.0,
    "primary": 70.0,
    "secondary": 60.0,
    "tertiary": 50.0,
    "motorway_link": 50.0,
    "trunk_link": 45.0,
    "primary_link": 40.0,
    "secondary_link": 40.0,
    "tertiary_link": 35.0,
    "unclassified": 40.0,
    "residential": 30.0,
    "living_street": 15.0,
}
FALLBACK_SPEED_KMH = 40.0

DEFAULT_MAX_SEGMENT_M = 250.0
# Junction-to-junction pieces shorter than this are degenerate (duplicate nodes, tiny
# slivers at complex junctions) and are dropped.
MIN_SEGMENT_M = 1.0


@dataclass(frozen=True)
class OsmWay:
    way_id: int
    node_ids: tuple[int, ...]
    coords: tuple[LonLat, ...]
    tags: dict[str, str]

    @property
    def highway(self) -> str:
        return self.tags.get("highway", "")


@dataclass(frozen=True)
class RoadPiece:
    osm_way_id: int
    part: int
    highway: str
    road_name: str
    baseline_speed_kmh: float
    coords: tuple[LonLat, ...]
    surface_type: str | None = None
    is_underpass_or_ford: bool = False

    @property
    def length_m(self) -> float:
        return line_length_m(self.coords)

    def wkt(self) -> str:
        return "LINESTRING(" + ", ".join(f"{x:.7f} {y:.7f}" for x, y in self.coords) + ")"


# --------------------------------------------------------------------------- Overpass


def build_overpass_query(
    bbox: Sequence[float] = MISRATA_BBOX,
    highways: Iterable[str] = DRIVABLE_HIGHWAYS,
    timeout_s: int = 180,
) -> str:
    """Overpass QL for public drivable ways in bbox, with node ids and geometry."""
    s, w, n, e = bbox
    if not (s < n and w < e):
        raise ValueError("bbox must be (south, west, north, east) with south<north, west<east")
    classes = "|".join(re.escape(h) for h in highways)
    return (
        f"[out:json][timeout:{timeout_s}];"
        f'way["highway"~"^({classes})$"]'
        '["area"!="yes"]["access"!~"^(private|no)$"]["motor_vehicle"!~"^(private|no)$"]'
        f"({s},{w},{n},{e});"
        "out body geom;"
    )


def parse_overpass(data: dict) -> list[OsmWay]:
    """Ways from an Overpass JSON response.

    Uses each way's inline ``geometry`` (``out geom``); falls back to separate node
    elements (``out body; >; out skel;``). Ways with fewer than two located nodes are skipped.
    """
    elements = data.get("elements", [])
    nodes = {
        el["id"]: (float(el["lon"]), float(el["lat"]))
        for el in elements
        if el.get("type") == "node" and "lat" in el
    }
    ways: list[OsmWay] = []
    for el in elements:
        if el.get("type") != "way":
            continue
        node_ids = tuple(int(n) for n in el.get("nodes", []))
        geometry = el.get("geometry")
        if geometry and len(geometry) == len(node_ids):
            coords = tuple((float(g["lon"]), float(g["lat"])) if g else None for g in geometry)
        else:
            coords = tuple(nodes.get(n) for n in node_ids)
        # Overpass nulls nodes outside the bbox in a clipped geometry: keep the located run.
        kept = [(n, c) for n, c in zip(node_ids, coords, strict=True) if c is not None]
        if len(kept) < 2:
            continue
        ways.append(
            OsmWay(
                way_id=int(el["id"]),
                node_ids=tuple(n for n, _ in kept),
                coords=tuple(c for _, c in kept),
                tags={str(k): str(v) for k, v in (el.get("tags") or {}).items()},
            )
        )
    return ways


# --------------------------------------------------------------------------- tags


_SPEED_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(km/h|kmh|kph|mph)?\s*$", re.IGNORECASE)


def baseline_speed(tags: dict[str, str]) -> float:
    """Free-flow speed in km/h from maxspeed (km/h or mph), else a per-class default."""
    match = _SPEED_RE.match(tags.get("maxspeed", ""))
    if match:
        value = float(match.group(1))
        if (match.group(2) or "").lower() == "mph":
            value *= 1.609344
        if 5 <= value <= 140:
            return round(value, 1)
    return DEFAULT_SPEED_KMH.get(tags.get("highway", ""), FALLBACK_SPEED_KMH)


def road_label(tags: dict[str, str]) -> str:
    """Display name: the local name (Arabic in Misrata), else English, else ref, else class."""
    for key in ("name", "name:ar", "name:en", "ref"):
        value = tags.get(key, "").strip()
        if value:
            return value[:255]
    highway = tags.get("highway", "road").replace("_", " ")
    return f"Unnamed {highway} road"


# --------------------------------------------------------------------------- geometry


def line_length_m(coords: Sequence[LonLat]) -> float:
    return sum(haversine_m(coords[i], coords[i + 1]) for i in range(len(coords) - 1))


def _cut_equal(coords: Sequence[LonLat], parts: int) -> list[list[LonLat]]:
    """Cut a polyline into `parts` pieces of equal length, keeping every original vertex."""
    if parts <= 1:
        return [list(coords)]
    legs = [haversine_m(coords[i], coords[i + 1]) for i in range(len(coords) - 1)]
    step = sum(legs) / parts
    pieces: list[list[LonLat]] = [[coords[0]]]
    walked = 0.0  # distance along the line at coords[i]
    next_cut = step
    for i, leg in enumerate(legs):
        a, b = coords[i], coords[i + 1]
        while len(pieces) < parts and leg > 0 and next_cut < walked + leg - 1e-6:
            f = (next_cut - walked) / leg
            cut = (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)
            pieces[-1].append(cut)
            pieces.append([cut])
            next_cut += step
        pieces[-1].append(b)
        walked += leg
    return pieces


def split_ways(
    ways: Sequence[OsmWay], max_length_m: float = DEFAULT_MAX_SEGMENT_M
) -> list[RoadPiece]:
    """Road pieces: each way split at junctions, then cut to at most max_length_m.

    A junction is a node used by two or more ways, or visited twice by one way (a loop).
    Parts are numbered from 0 along the way, so (osm_way_id, part) is a stable key.
    """
    if max_length_m <= 0:
        raise ValueError("max_length_m must be positive")
    use = Counter(n for w in ways for n in w.node_ids)
    out: list[RoadPiece] = []
    for way in ways:
        runs: list[list[LonLat]] = [[way.coords[0]]]
        last = len(way.node_ids) - 1
        for i in range(1, last + 1):
            runs[-1].append(way.coords[i])
            if i < last and use[way.node_ids[i]] > 1:
                runs.append([way.coords[i]])
        part = 0
        name, speed = road_label(way.tags), baseline_speed(way.tags)
        attrs = road_attributes(way.tags)
        for run in runs:
            length = line_length_m(run)
            if length < MIN_SEGMENT_M:
                continue
            for piece in _cut_equal(run, math.ceil(length / max_length_m)):
                out.append(
                    RoadPiece(
                        osm_way_id=way.way_id,
                        part=part,
                        highway=way.highway,
                        road_name=name,
                        baseline_speed_kmh=speed,
                        coords=tuple(piece),
                        surface_type=attrs.surface_type,
                        is_underpass_or_ford=attrs.is_underpass_or_ford,
                    )
                )
                part += 1
    return out


def priority(piece: RoadPiece) -> tuple[int, int, int]:
    """Sort key: major road classes first, then by way and part for determinism."""
    try:
        rank = DRIVABLE_HIGHWAYS.index(piece.highway)
    except ValueError:
        rank = len(DRIVABLE_HIGHWAYS)
    return rank, piece.osm_way_id, piece.part
