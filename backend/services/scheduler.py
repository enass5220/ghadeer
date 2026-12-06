"""Background jobs, run in-process by APScheduler (no paid queue or cron service).

1. poll_weather (every 15 min): Open-Meteo precipitation, rain and soil moisture at the
   city centre. Stores a row and caches is_raining = precipitation > 0. While it rains,
   the XGBoost model rescores every segment's ai_flood_probability.
2. detect_traffic_anomalies (every 5 min, only while raining): a segment whose average
   speed over the last 10 minutes is at most 15% of its baseline, from at least 3 pings,
   and with no active report, gets an automatic 'traffic_anomaly' report.
3. decay_confidence (every 15 min): C(t) = C0 * e^(-lambda * t), lambda = 0.05 while
   raining and 0.35 when dry; reports below 15 confidence are deactivated.
"""

import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import SessionLocal
from services import ml_predictor, weather

log = logging.getLogger("floodguard.scheduler")

# Traffic anomaly rule
ANOMALY_WINDOW_MINUTES = 10
ANOMALY_SPEED_RATIO_MAX = 0.15
ANOMALY_MIN_PINGS = 3
ANOMALY_SEVERITY = 2
ANOMALY_CONFIDENCE = 55.0

# Time decay
DECAY_LAMBDA_RAINING = 0.05
DECAY_LAMBDA_DRY = 0.35
DEACTIVATE_BELOW = 15.0


# --------------------------------------------------------------------------- pure rules


def speed_ratio(current_kmh: float, baseline_kmh: float) -> float:
    """R_speed = v_current / baseline_speed_kmh."""
    if baseline_kmh <= 0:
        raise ValueError("baseline speed must be positive")
    return current_kmh / baseline_kmh


def is_traffic_anomaly(
    current_kmh: float, baseline_kmh: float, pings: int, has_active_report: bool
) -> bool:
    return (
        not has_active_report
        and pings >= ANOMALY_MIN_PINGS
        and speed_ratio(current_kmh, baseline_kmh) <= ANOMALY_SPEED_RATIO_MAX
    )


def decay_lambda(is_raining: bool) -> float:
    return DECAY_LAMBDA_RAINING if is_raining else DECAY_LAMBDA_DRY


def decayed_confidence(c0: float, hours: float, is_raining: bool) -> float:
    """C(t) = C0 * e^(-lambda * t), t in hours."""
    return c0 * math.exp(-decay_lambda(is_raining) * max(0.0, hours))


# --------------------------------------------------------------------------- jobs (core)


async def run_weather_poll(
    session: AsyncSession, transport: httpx.AsyncBaseTransport | None = None
) -> weather.WeatherObservation:
    s = get_settings()
    obs = await weather.fetch_current_weather(s.city_center_lat, s.city_center_lon, transport)
    await weather.store_observation(session, obs)
    weather.cache.observation = obs
    if obs.is_raining:
        scored = await ml_predictor.score_segments(session, rain_inputs(obs))
        log.info("Scored %d segments with the flood model", scored)
    return obs


def rain_inputs(obs: weather.WeatherObservation) -> ml_predictor.RainInputs:
    return ml_predictor.RainInputs(
        precipitation_1h_mm=obs.precipitation_mm_h,
        precipitation_24h_mm=obs.precipitation_24h_mm,
        soil_moisture_m3m3=obs.soil_moisture_m3m3,
    )


@dataclass
class AnomalyCandidate:
    segment_id: int
    avg_speed_kmh: float
    baseline_speed_kmh: float
    pings: int
    has_active_report: bool


async def find_anomaly_candidates(session: AsyncSession) -> list[AnomalyCandidate]:
    rows = await session.execute(
        text(
            """
            SELECT t.segment_id, AVG(t.recorded_speed_kmh)::float AS avg_speed_kmh,
                   s.baseline_speed_kmh::float AS baseline_speed_kmh, COUNT(*) AS pings,
                   EXISTS (SELECT 1 FROM flood_reports r
                           WHERE r.segment_id = t.segment_id AND r.is_active) AS has_active_report
            FROM user_telemetry t
            JOIN road_segments s USING (segment_id)
            WHERE t.recorded_at >= NOW() - make_interval(mins => :window)
              AND s.baseline_speed_kmh > 0
            GROUP BY t.segment_id, s.baseline_speed_kmh
            """
        ),
        {"window": ANOMALY_WINDOW_MINUTES},
    )
    return [AnomalyCandidate(**r) for r in rows.mappings()]


async def run_traffic_anomaly_check(session: AsyncSession, is_raining: bool) -> list[int]:
    """Create traffic_anomaly reports; returns the segment ids flagged. No-op when dry."""
    if not is_raining:
        return []
    flagged = [
        c.segment_id
        for c in await find_anomaly_candidates(session)
        if is_traffic_anomaly(c.avg_speed_kmh, c.baseline_speed_kmh, c.pings, c.has_active_report)
    ]
    if flagged:
        await session.execute(
            text(
                """
                INSERT INTO flood_reports (segment_id, geom, severity_level,
                    vehicle_clearance_min, confidence_score, source_type, confirmations_count)
                SELECT s.segment_id, ST_LineInterpolatePoint(s.geom, 0.5), :severity,
                       :severity, :confidence, 'traffic_anomaly', 0
                FROM road_segments s
                WHERE s.segment_id = ANY(:ids)
                  -- re-check inside the statement in case a report arrived meanwhile
                  AND NOT EXISTS (SELECT 1 FROM flood_reports r
                                  WHERE r.segment_id = s.segment_id AND r.is_active)
                """
            ),
            {"severity": ANOMALY_SEVERITY, "confidence": ANOMALY_CONFIDENCE, "ids": flagged},
        )
    return flagged


async def run_confidence_decay(
    session: AsyncSession, is_raining: bool, now: datetime | None = None
) -> dict[str, int]:
    """Decay every active report since its confidence was last set; retire those below 15."""
    now = now or datetime.now(UTC)
    rows = (
        (
            await session.execute(
                text(
                    """
                SELECT report_id, confidence_score::float AS c,
                       COALESCE(confidence_updated_at, last_confirmed_at) AS since
                FROM flood_reports WHERE is_active
                """
                )
            )
        )
        .mappings()
        .all()
    )
    updates = []
    for r in rows:
        hours = (now - r["since"]).total_seconds() / 3600
        c = round(decayed_confidence(r["c"], hours, is_raining), 2)
        updates.append({"id": r["report_id"], "c": c, "active": c >= DEACTIVATE_BELOW, "now": now})
    if updates:
        await session.execute(
            text(
                """
                UPDATE flood_reports SET confidence_score = :c, is_active = :active,
                    confidence_updated_at = :now
                WHERE report_id = :id
                """
            ),
            updates,
        )
    return {
        "decayed": len(updates),
        "deactivated": sum(1 for u in updates if not u["active"]),
    }


# --------------------------------------------------------------------------- job wrappers


async def poll_weather_job() -> None:
    try:
        async with SessionLocal() as session:
            obs = await run_weather_poll(session)
            await session.commit()
        log.info("Weather: %.2f mm/h, raining=%s", obs.precipitation_mm_h, obs.is_raining)
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        log.warning("Weather poll failed: %s", exc)


async def _raining() -> bool:
    if weather.cache.observation is not None:
        return weather.cache.is_raining
    async with SessionLocal() as session:  # e.g. right after a restart
        return await weather.is_raining_now(session)


async def traffic_anomaly_job() -> None:
    if not await _raining():
        return  # dry: skip the check entirely
    async with SessionLocal() as session:
        flagged = await run_traffic_anomaly_check(session, is_raining=True)
        await session.commit()
    if flagged:
        log.info("Traffic anomalies flagged on segments %s", flagged)


async def decay_job() -> None:
    raining = await _raining()
    async with SessionLocal() as session:
        result = await run_confidence_decay(session, raining)
        await session.commit()
    log.info("Confidence decay (raining=%s): %s", raining, result)


def build_scheduler() -> AsyncIOScheduler:
    s = get_settings()
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        poll_weather_job,
        "interval",
        minutes=s.weather_poll_minutes,
        id="poll_weather",
        next_run_time=datetime.now(UTC),  # populate the cache at startup
    )
    scheduler.add_job(
        traffic_anomaly_job, "interval", minutes=s.anomaly_check_minutes, id="traffic_anomaly"
    )
    scheduler.add_job(decay_job, "interval", minutes=s.decay_minutes, id="confidence_decay")
    return scheduler
