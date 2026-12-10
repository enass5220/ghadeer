"""Street names for flood pins, from OpenStreetMap only (no paid geocoders).

1. The imported road network (road_segments) already carries each road's OSM name, Arabic
   first. A pin near a named segment takes that name: no network call at all.
2. Otherwise (a pin off the imported network, e.g. far outside the city or on a road the
   import skipped), the free Nominatim reverse geocoder is asked once. Its usage policy
   (https://operations.osmfoundation.org/policies/nominatim/) asks for at most one request
   per second, a User-Agent naming the application, and caching: all three are done here.
   Nominatim failures are never fatal: the report is stored without a name.
"""

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Literal

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings

log = logging.getLogger(__name__)

NameSource = Literal["osm_road", "nominatim"]

# Generic application User-Agent, as Nominatim requires (no personal contact details).
USER_AGENT = "FloodGuard/0.2 (open-source flood hazard map; OSM street names)"
MIN_INTERVAL_S = 1.0  # Nominatim: no more than 1 request per second
CACHE_SIZE = 4096
# Pins within ~11 m share one cached answer.
CACHE_DECIMALS = 4
# Address parts that name the street itself, best first.
ROAD_KEYS = ("road", "pedestrian", "footway", "path", "cycleway", "track", "residential")
# The OSM importer labels nameless ways like this; they are not street names.
UNNAMED_PREFIX = "Unnamed "


def is_real_name(name: str | None) -> bool:
    return bool(name and name.strip() and not name.startswith(UNNAMED_PREFIX))


def street_from_nominatim(payload: dict) -> str | None:
    """The street name in a Nominatim jsonv2 reverse result, if it found one."""
    address = payload.get("address") or {}
    for key in ROAD_KEYS:
        value = (address.get(key) or "").strip()
        if value:
            return value[:255]
    # A result that is itself a road (zoom 16-17) carries the name at the top level.
    if payload.get("category") == "highway" or payload.get("class") == "highway":
        value = (payload.get("name") or "").strip()
        if value:
            return value[:255]
    return None


class NominatimClient:
    """Reverse geocoding with a shared 1 request/second limit and an in-memory LRU cache."""

    def __init__(
        self,
        url: str,
        language: str = "ar",
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout_s: float = 6.0,
    ) -> None:
        self.url = url
        self.language = language
        self.transport = transport
        self.clock = clock
        self.sleep = sleep
        self.timeout_s = timeout_s
        self._lock = asyncio.Lock()
        self._last_call: float | None = None
        self._cache: OrderedDict[tuple[float, float], str | None] = OrderedDict()
        self.requests_made = 0

    def _key(self, lat: float, lng: float) -> tuple[float, float]:
        return (round(lat, CACHE_DECIMALS), round(lng, CACHE_DECIMALS))

    def _remember(self, key: tuple[float, float], name: str | None) -> None:
        self._cache[key] = name
        self._cache.move_to_end(key)
        while len(self._cache) > CACHE_SIZE:
            self._cache.popitem(last=False)

    async def street_name(self, lat: float, lng: float) -> str | None:
        key = self._key(lat, lng)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        async with self._lock:  # one request at a time, at least 1 s apart
            if key in self._cache:  # answered while we waited
                return self._cache[key]
            if self._last_call is not None:
                wait = MIN_INTERVAL_S - (self.clock() - self._last_call)
                if wait > 0:
                    await self.sleep(wait)
            self._last_call = self.clock()
            self.requests_made += 1
            try:
                async with httpx.AsyncClient(
                    transport=self.transport,
                    timeout=self.timeout_s,
                    headers={"User-Agent": USER_AGENT, "Accept-Language": self.language},
                ) as client:
                    res = await client.get(
                        self.url,
                        params={
                            "format": "jsonv2",
                            "lat": f"{lat:.6f}",
                            "lon": f"{lng:.6f}",
                            "zoom": 17,  # major and minor streets
                            "addressdetails": 1,
                            "accept-language": self.language,
                        },
                    )
                    res.raise_for_status()
                    name = street_from_nominatim(res.json())
            except (httpx.HTTPError, ValueError, TypeError) as exc:
                # Not cached: a later pin here may succeed once the service recovers.
                log.warning("Nominatim reverse lookup failed: %s", exc)
                return None
            self._remember(key, name)
            return name


_client: NominatimClient | None = None


def get_nominatim() -> NominatimClient:
    global _client
    if _client is None:
        s = get_settings()
        _client = NominatimClient(s.nominatim_reverse_url, language=s.street_name_language)
    return _client


async def osm_road_name(session: AsyncSession, lat: float, lng: float) -> str | None:
    """Name of the nearest named imported road within street_name_search_m of the pin."""
    return (
        await session.execute(
            text(
                """
                WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS g)
                SELECT s.road_name
                FROM road_segments s, pt
                WHERE s.road_name IS NOT NULL AND s.road_name <> ''
                  AND s.road_name NOT LIKE :unnamed
                  AND ST_DWithin(s.geom::geography, pt.g::geography, :radius)
                ORDER BY s.geom::geography <-> pt.g::geography
                LIMIT 1
                """
            ),
            {
                "lat": lat,
                "lng": lng,
                "radius": get_settings().street_name_search_m,
                "unnamed": UNNAMED_PREFIX + "%",
            },
        )
    ).scalar_one_or_none()


async def resolve_street_name(
    session: AsyncSession,
    lat: float,
    lng: float,
    nominatim: NominatimClient | None = None,
) -> tuple[str | None, NameSource | None]:
    """The street at a pin: the OSM road network first, then Nominatim if enabled."""
    name = await osm_road_name(session, lat, lng)
    if is_real_name(name):
        return name, "osm_road"
    if not get_settings().nominatim_enabled:
        return None, None
    name = await (nominatim or get_nominatim()).street_name(lat, lng)
    return (name, "nominatim") if name else (None, None)
