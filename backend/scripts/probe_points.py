"""Why is (or isn't) this spot a basin? Read-only diagnostics for known flood locations.

    python -m scripts.probe_points "32.3356,15.1052" "https://maps.app.goo.gl/..."

For each point (lat,lon or a Google Maps link, short links resolved) it prints:
 * the nearest imported road segments (same Overpass query and splitting as
   import_osm_roads, so way/part keys match road_segments), with their basin score,
   depression depth and elevation profile;
 * the DEM elevations on a 9 x 9 grid of 1-arc-second GLO-30 cells (~30 m) around the point,
   to show whether the terrain there is a low spot at all at this resolution.

Writes nothing to any database. Elevations come from --elevation-cache-file and, for
cells not in it, from Copernicus GLO-30 (or Open-Meteo with --dem open-meteo).
"""

import argparse
import json
import math
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import httpx

from scripts import import_osm_roads as imp
from services.elevation import LonLat
from services.osm_roads import (
    DRIVABLE_HIGHWAYS,
    MISRATA_BBOX,
    build_overpass_query,
    parse_overpass,
    split_ways,
)

MAIN_ROADS = DRIVABLE_HIGHWAYS[:10]
_PATTERNS = (
    re.compile(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)"),
    re.compile(r"/place/(-?\d+\.\d+),\s*(-?\d+\.\d+)"),
    re.compile(r"@(-?\d+\.\d+),(-?\d+\.\d+)"),
    re.compile(r"[?&](?:q|query|ll)=(-?\d+\.\d+),\s*(-?\d+\.\d+)"),
    re.compile(r"^\s*(-?\d+\.\d+)\s*,\s*(-?\d+\.\d+)\s*$"),
)


def parse_point(text: str) -> LonLat | None:
    """(lon, lat) from 'lat,lon' or a Google Maps URL, else None."""
    for pattern in _PATTERNS:
        m = pattern.search(text)
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            return lon, lat
    return None


def resolve_point(text: str, client: httpx.Client) -> LonLat:
    point = parse_point(text)
    if point:
        return point
    url = text.strip()
    for _ in range(5):  # follow short-link redirects by hand, reading each Location
        resp = client.get(url, follow_redirects=False)
        location = resp.headers.get("location")
        point = parse_point(location or "") or parse_point(str(resp.url))
        if point:
            return point
        if not location:
            break
        url = location
    raise ValueError(f"no coordinates found in {text!r}")


def point_segment_distance_m(p: LonLat, coords: Sequence[LonLat]) -> float:
    """Approximate shortest distance from p to a polyline (local flat projection)."""
    k = 111_320 * math.cos(math.radians(p[1]))

    def xy(c):
        return ((c[0] - p[0]) * k, (c[1] - p[1]) * 110_574)

    best = float("inf")
    for a, b in zip(coords, coords[1:], strict=False):
        (ax, ay), (bx, by) = xy(a), xy(b)
        dx, dy = bx - ax, by - ay
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
        best = min(best, ((ax + t * dx) ** 2 + (ay + t * dy) ** 2) ** 0.5)
    return best


def dem_window(center: LonLat, half: int = 4) -> list[list[imp.Cell]]:
    clat, clon = imp.cell_of(center)
    return [
        [(clat + r, clon + c) for c in range(-half, half + 1)] for r in range(half, -half - 1, -1)
    ]


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("points", nargs="+", help='"lat,lon" or a Google Maps link')
    p.add_argument("--elevation-cache-file", type=Path)
    p.add_argument("--overpass-file", type=Path)
    p.add_argument("--nearest", type=int, default=4)
    imp.add_dem_args(p)
    a = p.parse_args(argv)

    client = httpx.Client(timeout=30, headers={"User-Agent": imp.USER_AGENT})
    points = [(t, resolve_point(t, client)) for t in a.points]

    if a.overpass_file:
        data = json.loads(a.overpass_file.read_text(encoding="utf-8"))
    else:
        data = imp.fetch_overpass(build_overpass_query(MISRATA_BBOX, MAIN_ROADS))
    ways = [w for w in parse_overpass(data) if w.highway in MAIN_ROADS]
    pieces = split_ways(ways)

    grid = imp.ElevationGrid(
        client=client,
        limiter=imp.RateLimiter(500, 4500),
        budget=3000,
        cache=imp._read_cache_file(a.elevation_cache_file),
        dem=imp.make_dem(a, client),
    )
    print(f"{len(pieces)} main-road segments, {len(grid.cache)} cached elevation cells")
    # Score only roads near the points: a handful of lookups, never the whole city.
    near_pieces = [
        pc
        for pc in pieces
        if any(point_segment_distance_m(pt, pc.coords) < 300 for _, pt in points)
    ]
    scored = [s for s in imp.score_pieces(near_pieces, grid) if s.metrics]
    print(
        f"{len(scored)} segments within 300 m scored (hazard cutoff {imp.BASIN_HAZARD_ABOVE:g})\n"
    )

    for text, pt in points:
        print("=" * 78)
        print(f"point {pt[1]:.6f},{pt[0]:.6f}   ({text[:60]})")
        near = sorted(scored, key=lambda s: point_segment_distance_m(pt, s.piece.coords))
        for s in near[: a.nearest]:
            m, pc = s.metrics, s.piece
            d = point_segment_distance_m(pt, pc.coords)
            print(
                f"\n  {d:5.0f} m away: way {pc.osm_way_id}/{pc.part} {pc.highway} "
                f"'{pc.road_name}', {pc.length_m:.0f} m long"
            )
            print(
                f"    basin {m.basin_score:6.2f}  depth D {m.depression_depth:+.2f} m"
                f"  dh {m.delta_h:.2f} m"
                f"  min {s.min_elevation} max {s.max_elevation}"
            )
            print("    profile: " + " ".join(f"{q['elevation_m']:g}" for q in s.profile))
        grid.ensure(c for row in dem_window(pt) for c in row)
        here = grid.at(pt)
        window = [grid.cache[c] for row in dem_window(pt) for c in row]
        lower = sum(v < here for v in window)
        print(
            f"\n  DEM at the point: {here:g} m; {lower} of {len(window)} cells within ~360 m "
            f"are lower, mean {sum(window) / len(window):.2f} m"
        )
        print("  9x9 DEM grid (north up, ~30 m cells, [ ] = the point):")
        for row in dem_window(pt):
            print(
                "   "
                + " ".join(
                    f"[{grid.cache[c]:4.0f}]" if c == imp.cell_of(pt) else f" {grid.cache[c]:4.0f} "
                    for c in row
                )
            )
    imp._write_cache_file(a.elevation_cache_file, grid.cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
