"""Open-Meteo current conditions: fetch, persist, and an in-process `is_raining` cache."""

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


async def fetch_current_weather(
    lat: float, lon: float, transport: httpx.AsyncBaseTransport | None = None
) -> WeatherObservation:
    """Current precipitation (mm/h), rain, topsoil moisture and the 24 h rainfall total
    from the keyless Open-Meteo API."""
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
        precipitation_24h_mm=_last_24h_total(body.get("hourly")),
    )


def _last_24h_total(hourly: dict | None) -> float | None:
    """Sum of hourly precipitation over the 24 hours up to the current hour."""
    if not hourly or "time" not in hourly or "precipitation" not in hourly:
        return None
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:00")
    past = [i for i, t in enumerate(hourly["time"]) if t <= now]
    if not past:
        return None
    idx = past[-1]
    values = hourly["precipitation"][max(0, idx - 23) : idx + 1]
    return round(sum(v or 0.0 for v in values), 2)


async def store_observation(session: AsyncSession, obs: WeatherObservation) -> None:
    await session.execute(
        text(
            """
            INSERT INTO weather_observations (observed_at, latitude, longitude,
                precipitation_mm_h, rain_mm_h, soil_moisture_m3m3, precipitation_24h_mm,
                is_raining)
            VALUES (:observed_at, :latitude, :longitude, :precipitation_mm_h, :rain_mm_h,
                :soil_moisture_m3m3, :precipitation_24h_mm, :is_raining)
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
                       precipitation_24h_mm::float, is_raining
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
