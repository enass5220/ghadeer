"""Background jobs, run in-process by APScheduler (no paid queue or cron service).

1. poll_weather (every 15 min): Open-Meteo precipitation, rain and soil moisture at the
   city centre. Stores a row and caches is_raining = precipitation > 0. While it rains,
   the XGBoost model rescores every segment's ai_flood_probability.
2. detect_traffic_anomalies (every 5 min, only while raining): a segment whose average
   speed over the last 10 minutes is at most 15% of its baseline, from at least 3 pings,
   and with no active report, gets an automatic 'traffic_anomaly' report.
2b. forecast_flood_risk (hourly, and at startup): Open-Meteo's hourly rain forecast for
   the next 24 hours. The flood model scores every segment on each wet forecast hour and
   keeps its worst one (forecast_flood_probability, forecast_peak_at), so roads at risk are
   listed for a field check before the rain arrives.
2c. auto_retrain (hourly): once the rain is over (not raining, none forecast for 3 hours)
   and at least AUTO_RETRAIN_MIN_SAMPLES new field checks are queued (or the stored model
   predates a feature change), retrain the model,
   store it, and rescore the forecast. At most once per AUTO_RETRAIN_MIN_HOURS_BETWEEN.
2d. sync_mawasim (every 5 min, and at startup): Misrata flood reports from the Mawasim
   citizen site become 'external_feed' flood reports (services/mawasim.py). Once at startup,
   older reports (MAWASIM_BACKFILL_DAYS) are loaded as past, inactive hazards.
3. decay_confidence (every 15 min): the "still there" percentage of every flood spot.
   Floodwater in Misrata rarely drains or dries, so a spot someone saw stays on the map until
   someone says it is gone: a driver's "cleared" votes, an operator's "dry" check or archive,
   or Mawasim's "road reopened". Time alone only dims it: C(t) = C0 * e^(-lambda * t), with
   lambda = 0.002/h while raining and 0.01/h dry (0.001 and 0.005 for water an operator saw
   on site), and never below STILL_THERE_FLOOR (20%). A fresh 75% report takes about 5 dry
   days to fade to the floor, and then waits there for a check.
   Machine signals nobody has confirmed (an unconfirmed traffic anomaly) are not seen water:
   they keep the fast decay, lambda = 0.05 raining and 0.35 dry, and retire below 15.
   Each stretch of time decays at the rate of the weather during it, not the weather now. A
   free host sleeps and stops polling, so after a gap the missing hours come from
   Open-Meteo's hourly history. Time whose weather is still unknown decays at the slow rain
   rate: a missing reading must never fade a report faster than rain would.
   Human reports (drivers, Mawasim, operator-confirmed) are never retired by decay at all.
   A retired spot stays a known flood spot for future storms (migrations 010 and 011).
"""

import logging
import math
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import SessionLocal
from services import mawasim, ml_predictor, storm_log, weather

log = logging.getLogger("floodguard.scheduler")

# Traffic anomaly rule
ANOMALY_WINDOW_MINUTES = 10
ANOMALY_SPEED_RATIO_MAX = 0.15
ANOMALY_MIN_PINGS = 3
ANOMALY_SEVERITY = 2
ANOMALY_CONFIDENCE = 55.0

# Time decay of flood spots someone saw: very slow, and never below the floor. Only a
# confirmation that the water is gone retires one.
DECAY_LAMBDA_RAINING = 0.002
DECAY_LAMBDA_DRY = 0.01
# Water an operator confirmed on site fades even slower.
DECAY_LAMBDA_STANDING_RAINING = 0.001
DECAY_LAMBDA_STANDING_DRY = 0.005
STILL_THERE_FLOOR = 20.0
# Unconfirmed machine signals (nobody saw water) fade within hours and retire below 15.
DECAY_LAMBDA_UNCONFIRMED_RAINING = 0.05
DECAY_LAMBDA_UNCONFIRMED_DRY = 0.35
DEACTIVATE_BELOW = 15.0
# The same rule as app.queries.UNCONFIRMED_MACHINE_REPORT.
UNCONFIRMED_SQL = "source_type IN ('traffic_anomaly', 'ai_prediction') AND confirmations_count = 0"
# Reports a person stands behind: a driver's report, a Mawasim citizen report, or anything an
# operator confirmed on site. Decay never takes these off the map; only an explicit clear does
# (drivers' "cleared" votes, an operator's "dry" check or archive, Mawasim's "road reopened").
HUMAN_SQL = "source_type IN ('crowd_report', 'external_feed') OR field_verified_at IS NOT NULL"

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


def decay_lambda(is_raining: bool, standing: bool = False, unconfirmed: bool = False) -> float:
    if unconfirmed:
        return DECAY_LAMBDA_UNCONFIRMED_RAINING if is_raining else DECAY_LAMBDA_UNCONFIRMED_DRY
    if standing:
        return DECAY_LAMBDA_STANDING_RAINING if is_raining else DECAY_LAMBDA_STANDING_DRY
    return DECAY_LAMBDA_RAINING if is_raining else DECAY_LAMBDA_DRY


def floored(c0: float, c: float, unconfirmed: bool = False) -> float:
    """A seen spot never decays below STILL_THERE_FLOOR (nor rises: votes may have left it
    lower). Unconfirmed machine signals have no floor."""
    return c if unconfirmed else max(c, min(c0, STILL_THERE_FLOOR))


def decayed_confidence(
    c0: float, hours: float, is_raining: bool, standing: bool = False, unconfirmed: bool = False
) -> float:
    """C(t) = C0 * e^(-lambda * t), t in hours; floored for seen spots."""
    c = c0 * math.exp(-decay_lambda(is_raining, standing, unconfirmed) * max(0.0, hours))
    return floored(c0, c, unconfirmed)


def retires_by_decay(c: float, unconfirmed: bool) -> bool:
    """Only unconfirmed machine signals retire on time alone."""
    return unconfirmed and c < DEACTIVATE_BELOW


def weather_segments(
    since: datetime, now: datetime, spans: Iterable[weather.RainSpan]
) -> list[tuple[float, bool | None]]:
    """Split [since, now] into (hours, is_raining) pieces; None marks time no span covers."""
    pieces: list[tuple[float, bool | None]] = []

    def add(a: datetime, b: datetime, state: bool | None) -> None:
        if b > a:
            pieces.append(((b - a).total_seconds() / 3600, state))

    cursor = since
    for span in sorted(spans, key=lambda x: x.start):
        if cursor >= now:
            break
        if span.end <= cursor:
            continue
        start = min(max(span.start, cursor), now)
        add(cursor, start, None)
        end = min(span.end, now)
        add(start, end, span.is_raining)
        cursor = max(cursor, end)
    add(cursor, now, None)
    return pieces


def decay_exponent(
    since: datetime,
    now: datetime,
    spans: Iterable[weather.RainSpan],
    unknown_raining: bool = True,
    standing: bool = False,
    unconfirmed: bool = False,
) -> float:
    """Integral of lambda over [since, now], in hours: each span at its own rate, and time
    no span covers at the rate for `unknown_raining` (rain by default)."""
    return sum(
        decay_lambda(unknown_raining if state is None else state, standing, unconfirmed) * hours
        for hours, state in weather_segments(since, now, spans)
    )


def unknown_hours(since: datetime, now: datetime, spans: Iterable[weather.RainSpan]) -> float:
    return sum(h for h, state in weather_segments(since, now, spans) if state is None)


def should_auto_retrain(
    ready_samples: int,
    raining: bool,
    rain_expected_soon: bool,
    hours_since_trained: float | None,
    min_samples: int,
    min_hours_between: float,
) -> bool:
    """Retrain after a storm: enough new labels, no rain now or soon, not retrained lately."""
    return (
        ready_samples >= min_samples
        and not raining
        and not rain_expected_soon
        and (hours_since_trained is None or hours_since_trained >= min_hours_between)
    )


# Rain expected within this many hours postpones an automatic retrain.
RETRAIN_DRY_AHEAD_HOURS = 3


# --------------------------------------------------------------------------- jobs (core)


async def run_weather_poll(
    session: AsyncSession, transport: httpx.AsyncBaseTransport | None = None
) -> weather.WeatherObservation:
    s = get_settings()
    obs = await weather.fetch_current_weather(s.city_center_lat, s.city_center_lon, transport)
    await weather.store_observation(session, obs)
    weather.cache.observation = obs
    if obs.is_raining:
        rain = rain_inputs(obs)
        scored = await ml_predictor.score_segments(session, rain)
        log.info("Scored %d segments with the flood model", scored)
        if scored:
            await storm_log.snapshot(session, "observed", asdict(rain))
    return obs


async def run_forecast(
    session: AsyncSession,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> weather.RainForecast:
    """Fetch the 24 h rain forecast, score every segment on it, and record the run."""
    s = get_settings()
    fc = await weather.fetch_rain_forecast(s.city_center_lat, s.city_center_lon, now, transport)
    scored = await ml_predictor.score_forecast(session, fc)
    await weather.store_forecast(session, fc, scored)
    peak = fc.peak
    if scored and fc.wet_hours:
        await storm_log.snapshot(
            session,
            "forecast",
            {
                "total_mm": fc.total_mm,
                "horizon_hours": fc.horizon_hours,
                "first_rain_at": fc.first_rain_at,
                "peak_mm_h": peak.precipitation_1h_mm if peak else 0.0,
                "peak_at": peak.at if peak else None,
            },
        )
    log.info(
        "Forecast: %.1f mm over %d h (peak %.1f mm/h at %s); scored %d segments",
        fc.total_mm,
        fc.horizon_hours,
        peak.precipitation_1h_mm if peak else 0.0,
        peak.at.isoformat() if peak else "-",
        scored,
    )
    return fc


async def ready_training_samples(session: AsyncSession) -> int:
    return (
        await session.execute(
            text(
                "SELECT COUNT(*) FROM ai_field_verifications "
                "WHERE ready_for_training AND trained_at IS NULL"
            )
        )
    ).scalar_one()


async def rain_expected_soon(session: AsyncSession, now: datetime) -> bool:
    fc = await weather.latest_forecast(session)
    first = fc and fc["first_rain_at"]
    return bool(first and (first - now).total_seconds() < RETRAIN_DRY_AHEAD_HOURS * 3600)


def _hours_since_trained(now: datetime) -> float | None:
    trained_at = ml_predictor.get_predictor().meta.get("trained_at")
    if not trained_at:
        return None
    try:
        t = datetime.fromisoformat(str(trained_at))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=UTC)
    return (now - t).total_seconds() / 3600


async def run_auto_retrain(session: AsyncSession, now: datetime | None = None) -> bool:
    """Retrain if a storm is over and enough field checks are queued. True if retrained."""
    s = get_settings()
    now = now or datetime.now(UTC)
    if ml_predictor.retrain_in_progress():
        return False
    ready = await ready_training_samples(session)
    if ml_predictor.stored_model_outdated:
        ready = max(ready, s.auto_retrain_min_samples)  # relearn after a feature change
    if not should_auto_retrain(
        ready_samples=ready,
        raining=await weather.is_raining_now(session),
        rain_expected_soon=await rain_expected_soon(session, now),
        hours_since_trained=None
        if ml_predictor.stored_model_outdated
        else _hours_since_trained(now),
        min_samples=s.auto_retrain_min_samples,
        min_hours_between=s.auto_retrain_min_hours_between,
    ):
        return False
    info, _ = await ml_predictor.retrain()
    await ml_predictor.save_model_to_db(session)
    ml_predictor.stored_model_outdated = False
    log.info(
        "Auto-retrained the flood model on %s samples (F1 %s)",
        info.get("training_samples_count"),
        info.get("f1_score"),
    )
    return True


def rain_inputs(obs: weather.WeatherObservation) -> ml_predictor.RainInputs:
    return ml_predictor.RainInputs(
        precipitation_1h_mm=obs.precipitation_mm_h,
        precipitation_24h_mm=obs.precipitation_24h_mm,
        precipitation_3h_mm=obs.precipitation_3h_mm,
        precipitation_72h_mm=obs.precipitation_72h_mm,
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
    session: AsyncSession,
    is_raining: bool | None = None,
    now: datetime | None = None,
    spans: list[weather.RainSpan] | None = None,
) -> dict[str, int]:
    """Dim every active report since its confidence was last set.

    Seen spots fade slowly to STILL_THERE_FLOOR and stay active; only unconfirmed machine
    signals retire (below 15). Human reports (HUMAN_SQL) are never set inactive here: they
    stay on the map until explicitly cleared, and their place is kept in known_flood_spots
    for good (migration 011). With `spans`, each stretch decays at the weather of that
    stretch (unknown time at the rain rate). Without, the whole interval uses `is_raining`
    (rain when None).
    """
    now = now or datetime.now(UTC)
    unknown_raining = True if is_raining is None or spans is not None else is_raining
    rows = (
        (
            await session.execute(
                text(
                    f"""
                SELECT report_id, confidence_score::float AS c,
                       COALESCE(confidence_updated_at, last_confirmed_at) AS since,
                       field_verified_at IS NOT NULL AS standing,
                       ({UNCONFIRMED_SQL}) AND NOT ({HUMAN_SQL}) AS unconfirmed,
                       ({HUMAN_SQL}) AS human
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
        exponent = decay_exponent(
            r["since"], now, spans or [], unknown_raining, r["standing"], r["unconfirmed"]
        )
        c = round(floored(r["c"], r["c"] * math.exp(-exponent), r["unconfirmed"]), 2)
        updates.append(
            {
                "id": r["report_id"],
                "c": c,
                # a person's report stays until someone clears it, whatever its confidence
                "active": r["human"] or not retires_by_decay(c, r["unconfirmed"]),
                "now": now,
            }
        )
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
        "at_floor": sum(1 for u in updates if u["active"] and u["c"] <= STILL_THERE_FLOOR),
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


async def oldest_decay_start(session: AsyncSession) -> datetime | None:
    return (
        await session.execute(
            text(
                "SELECT MIN(COALESCE(confidence_updated_at, last_confirmed_at)) "
                "FROM flood_reports WHERE is_active"
            )
        )
    ).scalar_one_or_none()


async def rain_history(
    session: AsyncSession,
    now: datetime | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[weather.RainSpan]:
    """The weather since the oldest active report was last decayed.

    Normally the stored 15-minute observations cover it. When they leave a hole (the server
    slept, or polls failed, for longer than the stale window), Open-Meteo's hourly history
    is fetched for the whole window instead; if that fails too, the stored rows are used and
    the hole decays at the rain rate.
    """
    now = now or datetime.now(UTC)
    since = await oldest_decay_start(session)
    if since is None:
        return []
    stored = await weather.stored_rain_spans(session, since, now)
    if unknown_hours(since, now, stored) == 0:
        return stored  # the stored rows cover the whole window
    s = get_settings()
    try:
        history = await weather.fetch_rain_history(
            s.city_center_lat, s.city_center_lon, since, now, transport
        )
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        log.warning("Rain history fetch failed, unknown hours decay at the rain rate: %s", exc)
        return stored
    log.info("Backfilled %d hours of rain history since %s", len(history), since.isoformat())
    return history


async def decay_job() -> None:
    now = datetime.now(UTC)
    async with SessionLocal() as session:
        spans = await rain_history(session, now)
        result = await run_confidence_decay(session, now=now, spans=spans)
        await session.commit()
    log.info("Confidence decay over %d weather spans: %s", len(spans), result)


async def forecast_job() -> None:
    try:
        async with SessionLocal() as session:
            await run_forecast(session)
            await session.commit()
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        log.warning("Forecast scoring failed: %s", exc)


async def auto_retrain_job() -> None:
    try:
        async with SessionLocal() as session:
            retrained = await run_auto_retrain(session)
            await session.commit()
    except ml_predictor.RetrainError as exc:
        log.warning("Automatic retraining failed: %s", exc)
        return
    if retrained:
        await forecast_job()  # rescore the forecast with the new model


async def mawasim_job() -> None:
    try:
        async with SessionLocal() as session:
            result = await mawasim.run_sync(session)
            await session.commit()
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        log.warning("Mawasim sync failed: %s", exc)
        return
    log.info("Mawasim sync: %s", result.as_dict())


async def mawasim_backfill_job() -> None:
    days = get_settings().mawasim_backfill_days
    try:
        async with SessionLocal() as session:
            result = await mawasim.run_backfill(session, days)
            await session.commit()
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        log.warning("Mawasim backfill failed: %s", exc)
        return
    log.info("Mawasim backfill (%s days): %s", days, result.as_dict())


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
    scheduler.add_job(
        forecast_job,
        "interval",
        minutes=s.forecast_poll_minutes,
        id="forecast_flood_risk",
        # a free host sleeps between visits: score the forecast as soon as it wakes
        next_run_time=datetime.now(UTC),
    )
    if s.mawasim_enabled:
        scheduler.add_job(
            mawasim_job,
            "interval",
            minutes=s.mawasim_poll_minutes,
            id="sync_mawasim",
            next_run_time=datetime.now(UTC),
        )
        if s.mawasim_backfill_days > 0:  # once per start; stored reports are skipped
            scheduler.add_job(mawasim_backfill_job, "date", id="mawasim_backfill")
    if s.auto_retrain_enabled:
        scheduler.add_job(auto_retrain_job, "interval", minutes=60, id="auto_retrain")
    return scheduler
