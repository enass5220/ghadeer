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
    precipitation_72h_mm: float | None = None
    wind_speed_10m_kmh: float | None = None
    wind_direction_10m_deg: float | None = None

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
    """Current precipitation (mm/h), rain, topsoil moisture, wind at 10 m and the 3 h, 24 h
    and 72 h rainfall totals from the keyless Open-Meteo API. Wind is optional: a response
    without it leaves the wind fields None."""
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": ("precipitation,rain,soil_moisture_0_to_1cm,wind_speed_10m,wind_direction_10m"),
        "wind_speed_unit": "kmh",
        "hourly": "precipitation",
        "past_days": 3,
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
        precipitation_72h_mm=_last_hours_total(body.get("hourly"), 72),
        wind_speed_10m_kmh=num("wind_speed_10m"),
        wind_direction_10m_deg=num("wind_direction_10m"),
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


def _clamp(v: float | None, lo: float, hi: float) -> float | None:
    return None if v is None else min(max(float(v), lo), hi)


async def store_observation(session: AsyncSession, obs: WeatherObservation) -> None:
    await session.execute(
        text(
            """
            INSERT INTO weather_observations (observed_at, latitude, longitude,
                precipitation_mm_h, rain_mm_h, soil_moisture_m3m3, precipitation_24h_mm,
                precipitation_3h_mm, precipitation_72h_mm, wind_speed_10m_kmh,
                wind_direction_10m_deg, is_raining)
            VALUES (:observed_at, :latitude, :longitude, :precipitation_mm_h, :rain_mm_h,
                :soil_moisture_m3m3, :precipitation_24h_mm, :precipitation_3h_mm,
                :precipitation_72h_mm, :wind_speed_10m_kmh, :wind_direction_10m_deg,
                :is_raining)
            """
        ),
        {
            **obs.__dict__,
            "wind_speed_10m_kmh": _clamp(obs.wind_speed_10m_kmh, 0, 9999),
            "wind_direction_10m_deg": None
            if obs.wind_direction_10m_deg is None
            else round(obs.wind_direction_10m_deg) % 361,
            "is_raining": obs.is_raining,
        },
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
                       precipitation_24h_mm::float, precipitation_3h_mm::float,
                       precipitation_72h_mm::float, wind_speed_10m_kmh::float,
                       wind_direction_10m_deg::float, is_raining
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


# --------------------------------------------------------------------------- forecast
# The flood model needs the same rain inputs for a future hour as for now: that hour's
# rain, the 3 h, 24 h and 72 h totals ending at it (past rain included), and soil moisture.

FORECAST_HORIZON_HOURS = 24
# Rain over the last 3 days from which pooled water may still stand, even with no rain now.
LINGER_FROM_72H_MM = 5.0


@dataclass(frozen=True)
class ForecastHour:
    """Expected rain for the hour ending at `at` (Open-Meteo stamps hourly sums at the end)."""

    at: datetime
    precipitation_1h_mm: float
    precipitation_3h_mm: float
    precipitation_24h_mm: float
    soil_moisture_m3m3: float | None
    precipitation_72h_mm: float | None = None

    @property
    def is_wet(self) -> bool:
        """Rain now, or enough over the last 3 days for water to still stand."""
        return (
            self.precipitation_3h_mm > 0 or (self.precipitation_72h_mm or 0.0) >= LINGER_FROM_72H_MM
        )


@dataclass(frozen=True)
class RainForecast:
    fetched_at: datetime
    hours: list[ForecastHour]
    horizon_hours: int = FORECAST_HORIZON_HOURS

    @property
    def wet_hours(self) -> list[ForecastHour]:
        return [h for h in self.hours if h.is_wet]

    @property
    def total_mm(self) -> float:
        return round(sum(h.precipitation_1h_mm for h in self.hours), 2)

    @property
    def peak(self) -> ForecastHour | None:
        wet = [h for h in self.hours if h.precipitation_1h_mm > 0]
        return max(wet, key=lambda h: h.precipitation_1h_mm) if wet else None

    @property
    def first_rain_at(self) -> datetime | None:
        return next((h.at for h in self.hours if h.precipitation_1h_mm > 0), None)


def forecast_hours(
    hourly: dict, now: datetime, horizon_hours: int = FORECAST_HORIZON_HOURS
) -> list[ForecastHour]:
    """Rain inputs for every hour from the current one to `horizon_hours` ahead.

    `hourly` is Open-Meteo's hourly block (time, precipitation, optional soil moisture),
    which must include three days of past hours so the 72 h totals are complete.
    Missing values count as 0 mm.
    """
    times = [datetime.fromisoformat(t).replace(tzinfo=UTC) for t in hourly["time"]]
    rain = [float(v or 0.0) for v in hourly["precipitation"]]
    soil = hourly.get("soil_moisture_0_to_1cm") or [None] * len(times)
    current = now.replace(minute=0, second=0, microsecond=0, tzinfo=now.tzinfo or UTC)
    end = current + timedelta(hours=horizon_hours)
    out = []
    for i, at in enumerate(times):
        if at < current or at > end:
            continue
        out.append(
            ForecastHour(
                at=at,
                precipitation_1h_mm=round(rain[i], 2),
                precipitation_3h_mm=round(sum(rain[max(0, i - 2) : i + 1]), 2),
                precipitation_24h_mm=round(sum(rain[max(0, i - 23) : i + 1]), 2),
                soil_moisture_m3m3=float(soil[i]) if soil[i] is not None else None,
                precipitation_72h_mm=round(sum(rain[max(0, i - 71) : i + 1]), 2),
            )
        )
    return out


async def fetch_rain_forecast(
    lat: float,
    lon: float,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    horizon_hours: int = FORECAST_HORIZON_HOURS,
) -> RainForecast:
    """Hourly rain and soil moisture forecast for the next `horizon_hours` (keyless)."""
    now = now or datetime.now(UTC)
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "precipitation,soil_moisture_0_to_1cm",
        "past_days": 3,
        "forecast_days": 2 + horizon_hours // 24,
        "timezone": "UTC",
    }
    async with httpx.AsyncClient(timeout=15, transport=transport) as client:
        resp = await client.get(get_settings().open_meteo_forecast_url, params=params)
        resp.raise_for_status()
    return RainForecast(
        now, forecast_hours(resp.json()["hourly"], now, horizon_hours), horizon_hours
    )


async def store_forecast(session: AsyncSession, fc: RainForecast, segments_scored: int) -> None:
    peak = fc.peak
    await session.execute(
        text(
            """
            INSERT INTO rain_forecasts (fetched_at, horizon_hours, total_mm, peak_1h_mm,
                peak_rain_at, first_rain_at, wet_hours, segments_scored)
            VALUES (:fetched_at, :horizon, :total, :peak_mm, :peak_at, :first_at, :wet, :scored)
            """
        ),
        {
            "fetched_at": fc.fetched_at,
            "horizon": fc.horizon_hours,
            "total": fc.total_mm,
            "peak_mm": peak.precipitation_1h_mm if peak else 0.0,
            "peak_at": peak.at if peak else None,
            "first_at": fc.first_rain_at,
            "wet": len(fc.wet_hours),
            "scored": segments_scored,
        },
    )


async def latest_forecast(session: AsyncSession) -> dict | None:
    row = (
        (
            await session.execute(
                text(
                    """
                SELECT fetched_at, horizon_hours, total_mm::float, peak_1h_mm::float,
                       peak_rain_at, first_rain_at, wet_hours, segments_scored
                FROM rain_forecasts ORDER BY fetched_at DESC LIMIT 1
                """
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    return dict(row) if row else None
