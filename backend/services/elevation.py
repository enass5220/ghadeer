"""Topographical basin scoring from Copernicus DEM elevations (free).

For a road segment with elevation samples E along its length L (metres):

    delta_h   = max(E) - min(E)
    S         = delta_h / L                                  (steepness ratio)
    D         = AvgNeighborhoodElevation - min(E)            (depression depth, metres)
    B_score   = clamp(16 * D + 300 * delta_h / max(L, 30), 0, 100)

Scaled to Misrata's real terrain on GLO-30: a sag ~5 m below its surroundings scores past
the 75 hazard cutoff (about the deepest 1.7% of main-road segments, measured over 4,830 of
them in December 2026), 6.25 m saturates. L is floored at 30 m, the resolution of the Copernicus
GLO-30 DEM (class Glo30), so a short piece crossing one DEM step does not read as a ramp.

Heights come from Copernicus GLO-30 (1 arc-second, ~30 m, decimal metres), read from the
free AWS open-data tiles. Open-Meteo's Elevation API (GLO-90, ~90 m, whole metres) is the
fallback when rasterio is not installed.

The neighbourhood is a ring of points around the segment's lowest sample, so D says
how far the low point sits below its surroundings: a sag that collects water.
"""

import json
import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings

LonLat = tuple[float, float]

EARTH_RADIUS_M = 6_371_008.8
OPEN_METEO_MAX_COORDS = 100  # per request
DEFAULT_SAMPLE_SPACING_M = 20.0
DEFAULT_NEIGHBORHOOD_RADIUS_M = 150.0
NEIGHBORHOOD_POINTS = 8
DEPTH_WEIGHT = 16.0  # score points per metre of depression
STEEPNESS_WEIGHT = 300.0  # score points per unit of delta_h / max(L, DEM_RESOLUTION_M)
DEM_RESOLUTION_M = 30.0
GRID_PER_DEGREE = 3600  # 1 arc-second: the GLO-30 grid, as elevation_cells
GLO30_URL = "https://copernicus-dem-30m.s3.amazonaws.com/{0}/{0}.tif"


@dataclass(frozen=True)
class BasinMetrics:
    delta_h: float
    steepness_ratio: float
    depression_depth: float
    basin_score: float


@dataclass(frozen=True)
class SegmentElevation:
    profile: list[dict[str, float]]  # [{dist_m, elevation_m}, ...]
    min_elevation: float
    max_elevation: float
    length_m: float
    neighborhood_avg_m: float
    metrics: BasinMetrics


# --------------------------------------------------------------------------- math


def compute_basin_metrics(
    elevations: Sequence[float], length_m: float, neighborhood_elevations: Sequence[float]
) -> BasinMetrics:
    """Pure basin-score formula. Raises ValueError on empty input or non-positive length."""
    if not elevations or not neighborhood_elevations:
        raise ValueError("elevations and neighborhood_elevations must be non-empty")
    if length_m <= 0:
        raise ValueError("length_m must be positive")
    e_min, e_max = min(elevations), max(elevations)
    delta_h = e_max - e_min
    steepness = delta_h / length_m
    depression = sum(neighborhood_elevations) / len(neighborhood_elevations) - e_min
    raw = DEPTH_WEIGHT * depression + STEEPNESS_WEIGHT * delta_h / max(length_m, DEM_RESOLUTION_M)
    score = min(100.0, max(0.0, raw))
    return BasinMetrics(
        delta_h=round(delta_h, 3),
        steepness_ratio=round(steepness, 6),
        depression_depth=round(depression, 3),
        basin_score=round(score, 2),
    )


# --------------------------------------------------------------------------- geometry


def haversine_m(a: LonLat, b: LonLat) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(h))


def sample_line(
    coords: Sequence[LonLat], spacing_m: float = DEFAULT_SAMPLE_SPACING_M
) -> list[tuple[float, LonLat]]:
    """Points every ~spacing_m along a polyline, as (distance_from_start_m, (lon, lat)).

    Always includes both ends. Interpolation is linear in lon/lat, which is accurate
    at road-segment scale.
    """
    if len(coords) < 2:
        raise ValueError("a line needs at least two coordinates")
    legs = [haversine_m(coords[i], coords[i + 1]) for i in range(len(coords) - 1)]
    total = sum(legs)
    n = max(1, math.ceil(total / spacing_m))
    targets = [total * i / n for i in range(n + 1)]

    out: list[tuple[float, LonLat]] = []
    leg, leg_start = 0, 0.0
    for d in targets:
        while leg < len(legs) - 1 and d > leg_start + legs[leg]:
            leg_start += legs[leg]
            leg += 1
        frac = 0.0 if legs[leg] == 0 else min(1.0, (d - leg_start) / legs[leg])
        (x1, y1), (x2, y2) = coords[leg], coords[leg + 1]
        out.append((round(d, 1), (x1 + (x2 - x1) * frac, y1 + (y2 - y1) * frac)))
    return out


def ring_points(
    center: LonLat, radius_m: float = DEFAULT_NEIGHBORHOOD_RADIUS_M, n: int = NEIGHBORHOOD_POINTS
) -> list[LonLat]:
    """n points evenly spaced on a circle of radius_m around center."""
    lon, lat = center
    dlat = math.degrees(radius_m / EARTH_RADIUS_M)
    dlon = dlat / math.cos(math.radians(lat))
    return [
        (lon + dlon * math.sin(2 * math.pi * k / n), lat + dlat * math.cos(2 * math.pi * k / n))
        for k in range(n)
    ]


# --------------------------------------------------------------------------- GLO-30


def glo30_tile(point: LonLat) -> str:
    """Name of the 1-degree Copernicus GLO-30 tile holding point."""
    lon, lat = point
    ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
    return (
        f"Copernicus_DSM_COG_10_{ns}{abs(math.floor(lat)):02d}_00_"
        f"{ew}{abs(math.floor(lon)):03d}_00_DEM"
    )


class Glo30:
    """Copernicus GLO-30 heights from the free AWS open-data tiles (no key, no limits).

    Each 1-degree tile (7-25 MB around Misrata) is downloaded once into cache_dir and read
    locally. There is no tile over open sea (HTTP 404): those points are 0 m.
    """

    def __init__(self, cache_dir: Path, client: httpx.Client):
        import rasterio  # optional: pip install rasterio (ImportError -> use Open-Meteo)

        self._rasterio = rasterio
        self.cache_dir = cache_dir
        self.client = client
        self._tiles: dict[str, Any] = {}

    def _open(self, name: str) -> Any:
        if name not in self._tiles:
            path = self.cache_dir / f"{name}.tif"
            if not path.exists():
                resp = self.client.get(GLO30_URL.format(name))
                if resp.status_code == 404:
                    self._tiles[name] = None
                    return None
                resp.raise_for_status()
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                part = path.with_suffix(".part")
                part.write_bytes(resp.content)
                part.replace(path)
            self._tiles[name] = self._rasterio.open(path)
        return self._tiles[name]

    def heights(self, points: Sequence[LonLat]) -> list[float]:
        out = [0.0] * len(points)
        by_tile: dict[str, list[int]] = defaultdict(list)
        for i, p in enumerate(points):
            by_tile[glo30_tile(p)].append(i)
        for name, idx in by_tile.items():
            src = self._open(name)
            if src is not None:
                for i, v in zip(idx, src.sample([points[i] for i in idx], indexes=1), strict=True):
                    out[i] = round(float(v[0]), 2)
        return out

    def close(self) -> None:
        for src in self._tiles.values():
            if src is not None:
                src.close()


# --------------------------------------------------------------------------- Open-Meteo


async def fetch_elevations(
    points: Sequence[LonLat], transport: httpx.AsyncBaseTransport | None = None
) -> list[float]:
    """Elevation (m) for each point from the Open-Meteo Elevation API, 100 per request."""
    url = get_settings().open_meteo_elevation_url
    out: list[float] = []
    async with httpx.AsyncClient(timeout=20, transport=transport) as client:
        for i in range(0, len(points), OPEN_METEO_MAX_COORDS):
            chunk = points[i : i + OPEN_METEO_MAX_COORDS]
            params = {
                "latitude": ",".join(f"{lat:.6f}" for _, lat in chunk),
                "longitude": ",".join(f"{lon:.6f}" for lon, _ in chunk),
            }
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            values = resp.json()["elevation"]
            if len(values) != len(chunk):
                raise ValueError("Open-Meteo returned a different number of elevations")
            out.extend(float(v) for v in values)
    return out


async def score_segment_coords(
    coords: Sequence[LonLat],
    spacing_m: float = DEFAULT_SAMPLE_SPACING_M,
    neighborhood_radius_m: float = DEFAULT_NEIGHBORHOOD_RADIUS_M,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SegmentElevation:
    """Fetch elevations for a segment and its surroundings, then compute the basin score."""
    samples = sample_line(coords, spacing_m)
    elevations = await fetch_elevations([p for _, p in samples], transport)
    low_point = samples[min(range(len(elevations)), key=elevations.__getitem__)][1]
    neighborhood = await fetch_elevations(ring_points(low_point, neighborhood_radius_m), transport)
    length = samples[-1][0]
    return SegmentElevation(
        profile=[
            {"dist_m": d, "elevation_m": round(e, 2)}
            for (d, _), e in zip(samples, elevations, strict=True)
        ],
        min_elevation=round(min(elevations), 2),
        max_elevation=round(max(elevations), 2),
        length_m=length,
        neighborhood_avg_m=round(sum(neighborhood) / len(neighborhood), 2),
        metrics=compute_basin_metrics(elevations, length, neighborhood),
    )


async def rescore_segment(
    session: AsyncSession, segment_id: int, transport: httpx.AsyncBaseTransport | None = None
) -> SegmentElevation:
    """Recompute and store a segment's elevation profile, min/max and basin_risk_score."""
    geojson = (
        await session.execute(
            text("SELECT ST_AsGeoJSON(geom)::json FROM road_segments WHERE segment_id = :id"),
            {"id": segment_id},
        )
    ).scalar_one_or_none()
    if geojson is None:
        raise LookupError(f"segment {segment_id} not found")
    result = await score_segment_coords(
        [tuple(c) for c in geojson["coordinates"]], transport=transport
    )
    await session.execute(
        text(
            """
            UPDATE road_segments SET elevation_profile = CAST(:profile AS jsonb),
                min_elevation = :min_e, max_elevation = :max_e, basin_risk_score = :score
            WHERE segment_id = :id
            """
        ),
        {
            "profile": json.dumps(result.profile),
            "min_e": result.min_elevation,
            "max_e": result.max_elevation,
            "score": result.metrics.basin_score,
            "id": segment_id,
        },
    )
    return result
