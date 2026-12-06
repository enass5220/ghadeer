"""Background jobs (APScheduler, in-process; no paid queue or cron service needed).

- refresh_weather: pulls current precipitation for each segment's area from the free,
  keyless Open-Meteo API and stores it for the predictor.
- expire_stale_reports: retires crowd reports nobody has confirmed recently.
"""

import logging
from datetime import UTC, datetime

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import text

from app.config import get_settings
from app.db import SessionLocal

log = logging.getLogger("floodguard.scheduler")


async def fetch_precipitation(
    lat: float, lon: float, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, float]:
    """Return {'precipitation_1h_mm', 'precipitation_24h_mm'} for a point from Open-Meteo."""
    settings = get_settings()
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "precipitation",
        "past_days": 1,
        "forecast_days": 1,
        "timezone": "UTC",
    }
    async with httpx.AsyncClient(timeout=15, transport=transport) as client:
        resp = await client.get(settings.open_meteo_forecast_url, params=params)
        resp.raise_for_status()
    hourly = resp.json()["hourly"]
    times, values = hourly["time"], [v or 0.0 for v in hourly["precipitation"]]
    # Index of the current hour: last entry not in the future.
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:00")
    idx = max(i for i, t in enumerate(times) if t <= now)
    return {
        "precipitation_1h_mm": float(values[idx]),
        "precipitation_24h_mm": float(sum(values[max(0, idx - 23) : idx + 1])),
    }


async def refresh_weather() -> None:
    """Fetch rainfall at the network's centroid.

    One call covers a city-scale network; split by grid cell when the network grows.
    Feeding the result into the XGBoost predictor (to update
    road_segments.ai_flood_probability) is wired up once the model is trained.
    """
    async with SessionLocal() as session:
        row = (
            await session.execute(
                text(
                    "SELECT ST_Y(c) AS lat, ST_X(c) AS lon FROM "
                    "(SELECT ST_Centroid(ST_Collect(geom)) AS c FROM road_segments) s"
                )
            )
        ).one_or_none()
    if row is None or row.lat is None:
        return
    try:
        rain = await fetch_precipitation(row.lat, row.lon)
    except httpx.HTTPError as exc:
        log.warning("Open-Meteo request failed: %s", exc)
        return
    log.info("Rainfall at network centroid: %s", rain)


async def expire_stale_reports() -> int:
    settings = get_settings()
    async with SessionLocal() as session:
        result = await session.execute(
            text(
                """
                UPDATE flood_reports SET is_active = FALSE
                WHERE is_active
                  AND source_type IN ('crowd_report', 'traffic_anomaly')
                  AND last_confirmed_at < NOW() - make_interval(hours => :hours)
                """
            ),
            {"hours": settings.stale_report_hours},
        )
        await session.commit()
    if result.rowcount:
        log.info("Expired %d stale reports", result.rowcount)
    return result.rowcount


def build_scheduler() -> AsyncIOScheduler:
    settings = get_settings()
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        refresh_weather, "interval", minutes=settings.weather_poll_minutes, id="refresh_weather"
    )
    scheduler.add_job(expire_stale_reports, "interval", minutes=10, id="expire_stale_reports")
    return scheduler
