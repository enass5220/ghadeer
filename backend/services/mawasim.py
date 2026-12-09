"""Flood reports from Mawasim (mawasim-ly.netlify.app), a free Libyan citizen flood site.

Its owner agreed to FloodGuard reading the reports. The site has no JSON feed: its page
reads a public Firestore collection ("reports", last 24 hours), so this module reads the
same collection through Firestore's free REST API (no key needed while its rules allow
public reads; MAWASIM_FIRESTORE_API_KEY is sent when set).

Each sync (every MAWASIM_POLL_MINUTES):
  1. fetch the last 24 hours of reports,
  2. keep the ones in Misrata (city field, then within MAWASIM_MAX_DISTANCE_KM of the centre),
  3. locate each one: its lat/lng fields, else coordinates in its Google Maps link, else the
     link's redirect for short links (maps.app.goo.gl), resolved once per new report,
  4. upsert it as a flood_reports row with source_type 'external_feed', keyed on the
     Mawasim id, so a later sync updates the same row.

A one-time backfill (run_backfill, at startup and from POST /api/admin/mawasim/backfill)
loads the older reports Mawasim's database still keeps, up to MAWASIM_BACKFILL_DAYS back,
as retired hazards: training data and flood history, never a live alert.

Votes map onto FloodGuard's own: the filer plus every Mawasim "still closed" confirmation
count as confirmations, every "road reopened" vote as a denial. A report whose road
Mawasim marks reopened is retired (and stays a known flood spot on its road). A new
confirmation on Mawasim refreshes a report, and brings back one that had retired. Once a
report leaves Mawasim's 24-hour window it stays on our map like any crowd report: time only
fades it to 20%, and a "cleared" from a driver or an operator retires it.
"""

import logging
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings

log = logging.getLogger("floodguard.mawasim")

SOURCE = "mawasim"
MISRATA = "مصراتة"
FEED_WINDOW_HOURS = 24
FEED_LIMIT = 300
# Short links resolved per sync, so a burst of new reports never floods Google with requests.
MAX_LINK_RESOLUTIONS = 25
MAX_REDIRECTS = 4

# Mawasim report type -> FloodGuard severity (1 shallow, 2 curb-high, 3 impassable).
SEVERITY_BY_LEVEL = {
    "trapped": 3,  # people or cars stuck
    "closed": 3,  # road closed
    "deep": 3,  # deep water, danger
    "caution": 1,  # passable with care
    "drain": 1,  # drainage problem / standing water
}
DEFAULT_SEVERITY = 2

# The report API's vote arithmetic (app/routers/reports.py).
INITIAL_CONFIDENCE = 75.0
CONFIRM_BOOST = 15.0
DENY_PENALTY = 25.0
DEACTIVATE_BELOW = 15.0


# --------------------------------------------------------------------------- parsing


def firestore_value(v: dict[str, Any]) -> Any:
    """Decode one Firestore REST typed value."""
    if "nullValue" in v:
        return None
    if "booleanValue" in v:
        return bool(v["booleanValue"])
    if "integerValue" in v:
        return int(v["integerValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "timestampValue" in v:
        return parse_timestamp(v["timestampValue"])
    if "stringValue" in v:
        return v["stringValue"]
    if "geoPointValue" in v:
        g = v["geoPointValue"]
        return {"lat": g.get("latitude"), "lng": g.get("longitude")}
    if "mapValue" in v:
        return {k: firestore_value(x) for k, x in v["mapValue"].get("fields", {}).items()}
    if "arrayValue" in v:
        return [firestore_value(x) for x in v["arrayValue"].get("values", [])]
    return None


def parse_timestamp(s: str) -> datetime:
    # Firestore sends up to nanoseconds; Python parses at most microseconds.
    s = re.sub(r"(\.\d{6})\d+", r"\1", s.replace("Z", "+00:00"))
    t = datetime.fromisoformat(s)
    return t if t.tzinfo else t.replace(tzinfo=UTC)


_COORD_PATTERNS = (
    re.compile(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)"),
    re.compile(r"[?&](?:q|query|ll|destination|daddr)=(-?\d+\.\d+),\s*\+?(-?\d+\.\d+)"),
    re.compile(r"@(-?\d+\.\d+),(-?\d+\.\d+)"),
    re.compile(r"(?:^|/)(-?\d{1,2}\.\d{3,}),\s*\+?(-?\d{1,3}\.\d{3,})"),
)
_GOOGLE_LINK = re.compile(
    r"^https://(maps\.app\.goo\.gl|goo\.gl|g\.co|(www\.|maps\.)?google\.[a-z.]+)/", re.I
)


def coords_from_link(url: str | None) -> tuple[float, float] | None:
    """(lat, lng) written in a map link, as Mawasim's own page reads them."""
    if not url:
        return None
    t = str(url)
    for _ in range(2):  # consent pages wrap the real link, encoded once more
        t = unquote(t)
    for p in _COORD_PATTERNS:
        m = p.search(t)
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def is_google_link(url: str | None) -> bool:
    return bool(url and _GOOGLE_LINK.match(url))


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


@dataclass
class MawasimReport:
    id: str
    reported_at: datetime
    city: str
    level: str | None
    place: str
    note: str
    map_url: str | None
    lat: float | None
    lng: float | None
    confirms: int
    opens: int
    cleared: bool

    @property
    def severity(self) -> int:
        return SEVERITY_BY_LEVEL.get(self.level or "", DEFAULT_SEVERITY)

    @property
    def confirmations(self) -> int:
        """The filer plus each later confirmation, as FloodGuard counts its own reports."""
        return 1 + self.confirms

    @property
    def confidence(self) -> float:
        c = INITIAL_CONFIDENCE + CONFIRM_BOOST * self.confirms - DENY_PENALTY * self.opens
        return max(0.0, min(100.0, c))

    @property
    def active(self) -> bool:
        return not self.cleared and self.confidence >= DEACTIVATE_BELOW

    def located(self) -> tuple[float, float] | None:
        if self.lat is not None and self.lng is not None:
            return self.lat, self.lng
        return coords_from_link(self.map_url)


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _int(v: Any) -> int:
    n = _num(v)
    return max(0, int(n)) if n is not None else 0


def parse_document(doc: dict[str, Any]) -> MawasimReport | None:
    """A Firestore REST document -> MawasimReport, or None if it lacks an id or time."""
    f = {k: firestore_value(v) for k, v in doc.get("fields", {}).items()}
    doc_id = str(doc.get("name", "")).rsplit("/", 1)[-1]
    t = f.get("t")
    if not doc_id or not isinstance(t, datetime):
        return None
    return MawasimReport(
        id=doc_id,
        reported_at=t,
        city=str(f.get("city") or ""),
        level=str(f["level"]) if f.get("level") else None,
        place=str(f.get("place") or "")[:300],
        note=str(f.get("note") or "")[:1000],
        map_url=str(f["map"]) if f.get("map") else None,
        lat=_num(f.get("lat")),
        lng=_num(f.get("lng")),
        confirms=_int(f.get("confirms")),
        opens=_int(f.get("opens")),
        cleared=bool(f.get("cleared")),
    )


def parse_run_query(payload: list[dict[str, Any]]) -> list[MawasimReport]:
    out = []
    for item in payload:
        doc = item.get("document")
        if doc:
            r = parse_document(doc)
            if r:
                out.append(r)
    return out


# --------------------------------------------------------------------------- network


def _client(transport: httpx.AsyncBaseTransport | None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=20,
        transport=transport,
        headers={"User-Agent": "FloodGuard/0.2 (flood warning; reads Mawasim with permission)"},
    )


def _t_filter(op: str, at: datetime) -> dict[str, Any]:
    return {
        "fieldFilter": {
            "field": {"fieldPath": "t"},
            "op": op,
            "value": {"timestampValue": at.astimezone(UTC).isoformat().replace("+00:00", "Z")},
        }
    }


async def fetch_window(
    since: datetime,
    before: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    max_pages: int = 1,
) -> list[MawasimReport]:
    """Reports filed after `since` (and before `before`), newest first, FEED_LIMIT a page."""
    s = get_settings()
    url = (
        f"https://firestore.googleapis.com/v1/projects/{s.mawasim_firestore_project}"
        "/databases/(default)/documents:runQuery"
    )
    params = {"key": s.mawasim_firestore_api_key} if s.mawasim_firestore_api_key else None
    out: list[MawasimReport] = []
    async with _client(transport) as c:
        for _ in range(max_pages):
            filters = [_t_filter("GREATER_THAN", since)]
            if before is not None:
                filters.append(_t_filter("LESS_THAN", before))
            where = (
                filters[0]
                if len(filters) == 1
                else {"compositeFilter": {"op": "AND", "filters": filters}}
            )
            body = {
                "structuredQuery": {
                    "from": [{"collectionId": "reports"}],
                    "where": where,
                    "orderBy": [{"field": {"fieldPath": "t"}, "direction": "DESCENDING"}],
                    "limit": FEED_LIMIT,
                }
            }
            r = await c.post(url, params=params, json=body)
            r.raise_for_status()
            page = parse_run_query(r.json())
            out.extend(page)
            if len(page) < FEED_LIMIT:
                break
            before = min(x.reported_at for x in page)  # next page: older than this one
    return out


async def fetch_reports(
    now: datetime | None = None, transport: httpx.AsyncBaseTransport | None = None
) -> list[MawasimReport]:
    """The last 24 hours of Mawasim reports, newest first (the same query its page runs)."""
    now = now or datetime.now(UTC)
    return await fetch_window(now - timedelta(hours=FEED_WINDOW_HOURS), None, transport)


async def resolve_link(
    url: str, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[float, float] | None:
    """Follow a short Google Maps link's redirects (no page is downloaded) to its coordinates."""
    if not is_google_link(url):
        return None
    async with _client(transport) as c:
        current = url
        for _ in range(MAX_REDIRECTS):
            r = await c.get(current, follow_redirects=False)
            location = r.headers.get("location")
            if not location:
                return coords_from_link(str(r.url))
            current = str(r.url.join(location))
            found = coords_from_link(current)
            if found:
                return found
    return None


# --------------------------------------------------------------------------- sync


@dataclass
class SyncResult:
    fetched: int = 0
    in_city: int = 0
    inserted: int = 0
    updated: int = 0
    unlocated: int = 0
    out_of_area: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


def in_misrata(r: MawasimReport) -> bool:
    return r.city == MISRATA


async def _known_ids(session: AsyncSession, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    rows = await session.execute(
        text(
            "SELECT external_id FROM flood_reports "
            "WHERE external_source = :src AND external_id = ANY(:ids)"
        ),
        {"src": SOURCE, "ids": ids},
    )
    return {r[0] for r in rows}


UPDATE_SQL = """
UPDATE flood_reports SET
    -- a new Mawasim confirmation refreshes the report like a FloodGuard confirmation
    confidence_score = CASE
        WHEN :confirmations > confirmations_count THEN LEAST(100, GREATEST(confidence_score,
            :confidence))
        WHEN :denials > denials_count THEN GREATEST(0, confidence_score
            - :penalty * (:denials - denials_count))
        ELSE confidence_score END,
    last_confirmed_at = CASE WHEN :confirmations > confirmations_count THEN NOW()
                             ELSE last_confirmed_at END,
    confidence_updated_at = CASE
        WHEN :confirmations > confirmations_count OR :denials > denials_count THEN NOW()
        ELSE confidence_updated_at END,
    is_active = CASE
        WHEN :cleared THEN FALSE
        WHEN :confirmations > confirmations_count THEN TRUE
        WHEN :denials > denials_count
            THEN is_active AND confidence_score - :penalty * (:denials - denials_count) >= :floor
        ELSE is_active END,
    severity_level = :severity, vehicle_clearance_min = :severity,
    confirmations_count = GREATEST(confirmations_count, :confirmations),
    denials_count = GREATEST(denials_count, :denials),
    external_kind = :kind, external_note = :note
WHERE external_source = :src AND external_id = :id
"""

INSERT_SQL = """
WITH pt AS (SELECT ST_SetSRID(ST_MakePoint(:lng, :lat), 4326) AS g),
nearest AS (
    SELECT s.segment_id
    FROM road_segments s, pt
    WHERE ST_DWithin(s.geom::geography, pt.g::geography, :snap)
    ORDER BY s.geom::geography <-> pt.g::geography
    LIMIT 1
)
INSERT INTO flood_reports (segment_id, geom, severity_level, vehicle_clearance_min,
    confidence_score, source_type, confirmations_count, denials_count, created_at,
    last_confirmed_at, confidence_updated_at, is_active, external_source, external_id,
    external_kind, external_place, external_note, external_url)
SELECT (SELECT segment_id FROM nearest), pt.g, :severity, :severity, :confidence,
       'external_feed', :confirmations, :denials, :reported_at, :reported_at, NOW(), :active,
       :src, :id, :kind, :place, :note, :url
FROM pt
ON CONFLICT (external_source, external_id) DO NOTHING
"""


def _params(r: MawasimReport) -> dict[str, Any]:
    return {
        "src": SOURCE,
        "id": r.id,
        "severity": r.severity,
        "confidence": r.confidence,
        "confirmations": r.confirmations,
        "denials": r.opens,
        "cleared": r.cleared,
        "kind": r.level,
        "note": r.note or None,
        "penalty": DENY_PENALTY,
        "floor": DEACTIVATE_BELOW,
    }


async def sync_reports(
    session: AsyncSession,
    reports: list[MawasimReport],
    transport: httpx.AsyncBaseTransport | None = None,
    historical: bool = False,
    max_resolutions: int = MAX_LINK_RESOLUTIONS,
) -> SyncResult:
    """Upsert the Misrata reports among `reports` into flood_reports.

    historical: past reports from the backfill. They go in retired (is_active FALSE), so they
    feed the model and the flood history without alerting anyone, and reports already stored
    are left as they are.
    """
    s = get_settings()
    result = SyncResult(fetched=len(reports))
    city = [r for r in reports if in_misrata(r)]
    result.in_city = len(city)
    known = await _known_ids(session, [r.id for r in city])
    resolutions = 0
    for r in city:
        if r.id in known:
            if historical:
                continue
            await session.execute(text(UPDATE_SQL), _params(r))
            result.updated += 1
            continue
        pos = r.located()
        if pos is None and r.map_url and resolutions < max_resolutions:
            resolutions += 1
            try:
                pos = await resolve_link(r.map_url, transport)
            except httpx.HTTPError as exc:
                log.info("Could not resolve the map link of Mawasim report %s: %s", r.id, exc)
        if pos is None:
            result.unlocated += 1
            continue
        lat, lng = pos
        if distance_km(lat, lng, s.city_center_lat, s.city_center_lon) > s.mawasim_max_distance_km:
            result.out_of_area += 1
            continue
        await session.execute(
            text(INSERT_SQL),
            {
                **_params(r),
                "lat": lat,
                "lng": lng,
                "snap": s.snap_distance_m,
                "reported_at": r.reported_at,
                "active": r.active and not historical,
                "place": r.place or None,
                "url": r.map_url,
            },
        )
        result.inserted += 1
    return result


async def run_sync(
    session: AsyncSession,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SyncResult:
    reports = await fetch_reports(now, transport)
    return await sync_reports(session, reports, transport)


# The backfill resolves more short links than a regular sync, but still a bounded number.
BACKFILL_MAX_LINK_RESOLUTIONS = 300
BACKFILL_MAX_PAGES = 20


async def run_backfill(
    session: AsyncSession,
    days: float,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SyncResult:
    """Load reports older than the live 24 h window, up to `days` back, as past hazards.

    Mawasim's page shows only the last 24 hours, but its database keeps older reports. Safe
    to run again: reports already stored are skipped (and their links never re-resolved).
    """
    now = now or datetime.now(UTC)
    live_from = now - timedelta(hours=FEED_WINDOW_HOURS)
    if days * 24 <= FEED_WINDOW_HOURS:
        return SyncResult()
    reports = await fetch_window(
        now - timedelta(days=days), live_from, transport, max_pages=BACKFILL_MAX_PAGES
    )
    return await sync_reports(
        session,
        reports,
        transport,
        historical=True,
        max_resolutions=BACKFILL_MAX_LINK_RESOLUTIONS,
    )
