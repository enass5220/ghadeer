"""Open-Meteo current conditions: fetch, persist, and an in-process `is_raining` cache.

Also the rain history used by confidence decay: hour-by-hour Open-Meteo precipitation for a
past window (to cover the hours a sleeping free-tier server never polled), and the stored
observations as a fallback.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings


@dataclass
class WeatherObservation:
    observed_at: datetime
    latitude: float
    longitude: float
    precipitation_mm_h: float
    rain_mm_h: float | None
    soil_moisture_m3m3: float | None
    precipitation_24h_mm: float | None = None
    precipitation_3h_mm: float | None = None

    @property
    def is_raining(self) -> bool:
        return self.precipitation_mm_h > 0


@dataclass
class WeatherCache:
    """Latest poll result, shared by the scheduler jobs in this process."""

    observation: WeatherObservation | None = None

    @property
    def is_raining(self) -> bool:
        return bool(self.observation and self.observation.is_raining)


cache = WeatherCache()

# Open-Meteo's forecast endpoint serves at most this many past days.
MAX_PAST_DAYS = 92


@dataclass(frozen=True)
class RainSpan:
    """A stretch of time whose weather is known: raining or dry throughout."""

    start: datetime
    end: datetime
    is_raining: bool


async def fetch_current_weather(
    lat: float, lon: float, transport: httpx.AsyncBaseTransport | None = None
) -> WeatherObservation:
    """Current precipitation (mm/h), rain, topsoil moisture and the 3 h and 24 h rainfall
    totals from the keyless Open-Meteo API."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "precipitation,rain,soil_moisture_0_to_1cm",
        "hourly": "precipitation",
        "past_days": 1,
        "forecast_days": 1,
        "timezone": "UTC",
    }
    async with httpx.AsyncClient(timeout=15, transport=transport) as client:
        resp = await client.get(get_settings().open_meteo_forecast_url, params=params)
        resp.raise_for_status()
    body = resp.json()
    cur = body["current"]

    def num(key: str) -> float | None:
        v = cur.get(key)
        return float(v) if v is not None else None

    return WeatherObservation(
        observed_at=datetime.now(UTC),
        latitude=lat,
        longitude=lon,
        precipitation_mm_h=num("precipitation") or 0.0,
        rain_mm_h=num("rain"),
        soil_moisture_m3m3=num("soil_moisture_0_to_1cm"),
        precipitation_24h_mm=_last_hours_total(body.get("hourly"), 24),
        precipitation_3h_mm=_last_hours_total(body.get("hourly"), 3),
    )


def _last_24h_total(hourly: dict | None) -> float | None:
    return _last_hours_total(hourly, 24)


def _last_hours_total(hourly: dict | None, hours: int) -> float | None:
    """Sum of hourly precipitation over the `hours` hours up to the current hour."""
    if not hourly or "time" not in hourly or "precipitation" not in hourly:
        return None
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:00")
    past = [i for i, t in enumerate(hourly["time"]) if t <= now]
    if not past:
        return None
    idx = past[-1]
    values = hourly["precipitation"][max(0, idx - hours + 1) : idx + 1]
    return round(sum(v or 0.0 for v in values), 2)


async def store_observation(session: AsyncSession, obs: WeatherObservation) -> None:
    await session.execute(
        text(
            """
            INSERT INTO weather_observations (observed_at, latitude, longitude,
                precipitation_mm_h, rain_mm_h, soil_moisture_m3m3, precipitation_24h_mm,
                precipitation_3h_mm, is_raining)
            VALUES (:observed_at, :latitude, :longitude, :precipitation_mm_h, :rain_mm_h,
                :soil_moisture_m3m3, :precipitation_24h_mm, :precipitation_3h_mm, :is_raining)
            """
        ),
        {**obs.__dict__, "is_raining": obs.is_raining},
    )


async def latest_observation(session: AsyncSession) -> dict | None:
    """Most recent stored observation, with an `is_stale` flag."""
    row = (
        (
            await session.execute(
                text(
                    """
                SELECT observed_at, latitude, longitude, precipitation_mm_h::float,
                       rain_mm_h::float, soil_moisture_m3m3::float,
                       precipitation_24h_mm::float, precipitation_3h_mm::float, is_raining
                FROM weather_observations ORDER BY observed_at DESC LIMIT 1
                """
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    stale_after = timedelta(minutes=get_settings().weather_stale_minutes)
    return {**row, "is_stale": datetime.now(UTC) - row["observed_at"] > stale_after}


async def is_raining_now(session: AsyncSession) -> bool:
    """Raining according to the latest observation that is still fresh.

    Read from the database so every API worker agrees, not just the scheduler's process.
    """
    obs = await latest_observation(session)
    return bool(obs and obs["is_raining"] and not obs["is_stale"])


async def fetch_rain_history(
    lat: float,
    lon: float,
    since: datetime,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[RainSpan]:
    """Hourly rain/dry spans from `since` to `now`, from Open-Meteo's keyless forecast API.

    Each hourly value is the precipitation of the preceding hour, so the value stamped T
    covers [T - 1h, T]. Hours with no value are left out (unknown).
    """
    now = now or datetime.now(UTC)
    days = math.ceil(max(0.0, (now - since).total_seconds()) / 86400) + 1
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "precipitation",
        "past_days": min(MAX_PAST_DAYS, days),
        "forecast_days": 1,
        "timezone": "UTC",
    }
    async with httpx.AsyncClient(timeout=15, transport=transport) as client:
        resp = await client.get(get_settings().open_meteo_forecast_url, params=params)
        resp.raise_for_status()
    hourly = resp.json()["hourly"]
    spans = []
    for stamp, mm in zip(hourly["time"], hourly["precipitation"], strict=True):
        if mm is None:
            continue
        end = datetime.fromisoformat(stamp).replace(tzinfo=UTC)
        start = end - timedelta(hours=1)
        if end <= since or start >= now:
            continue
        spans.append(RainSpan(start, end, float(mm) > 0))
    return spans


async def stored_rain_spans(
    session: AsyncSession, since: datetime, now: datetime | None = None
) -> list[RainSpan]:
    """Spans from the stored observations: each one holds until the next observation, but
    never longer than the stale window. Time past that window is left out (unknown)."""
    now = now or datetime.now(UTC)
    stale_after = timedelta(minutes=get_settings().weather_stale_minutes)
    rows = (
        await session.execute(
            text(
                """
                SELECT observed_at, is_raining FROM weather_observations
                WHERE observed_at >= :from AND observed_at <= :now
                ORDER BY observed_at
                """
            ),
            {"from": since - stale_after, "now": now},
        )
    ).all()
    spans = []
    for i, (observed_at, raining) in enumerate(rows):
        end = observed_at + stale_after
        if i + 1 < len(rows):
            end = min(end, rows[i + 1][0])
        if end > observed_at:
            spans.append(RainSpan(observed_at, end, bool(raining)))
    return spans
