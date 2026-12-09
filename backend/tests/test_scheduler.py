"""Traffic anomaly trigger, exponential time decay, and the weather poll.

The decay tests that check the weather-span arithmetic use unconfirmed traffic anomalies,
whose fast rates (0.05 raining, 0.35 dry) make each stretch easy to tell apart. Flood spots
someone saw decay at the same spans, only far slower and never below the 20% floor.
"""

import math
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from services import weather
from services.scheduler import (
    STILL_THERE_FLOOR,
    decay_exponent,
    decayed_confidence,
    is_traffic_anomaly,
    rain_history,
    run_confidence_decay,
    run_traffic_anomaly_check,
    run_weather_poll,
    unknown_hours,
)
from services.weather import RainSpan
from tests.conftest import set_weather

# ---------------------------------------------------------------- pure rules


@pytest.mark.parametrize(
    ("speed", "baseline", "pings", "has_report", "expected"),
    [
        (6.0, 40.0, 3, False, True),  # ratio 0.15 exactly: triggers
        (6.1, 40.0, 3, False, False),  # just above 0.15
        (2.0, 40.0, 2, False, False),  # too few pings
        (2.0, 40.0, 10, True, False),  # already reported
        (0.0, 50.0, 5, False, True),  # standstill
    ],
)
def test_traffic_anomaly_rule(speed, baseline, pings, has_report, expected):
    assert is_traffic_anomaly(speed, baseline, pings, has_report) is expected


def test_decay_formula():
    assert decayed_confidence(80, 0, True) == 80
    assert decayed_confidence(80, 10, True) == pytest.approx(80 * math.exp(-0.02))
    assert decayed_confidence(80, 10, False) == pytest.approx(80 * math.exp(-0.1))
    assert decayed_confidence(80, 10, True, unconfirmed=True) == pytest.approx(80 * math.exp(-0.5))
    assert decayed_confidence(80, 10, False, unconfirmed=True) == pytest.approx(80 * math.exp(-3.5))


def test_seen_spots_fade_to_the_floor_and_wait_there():
    # A fresh 75% report: still above 50% after two dry days, at the floor after ~5.5 days,
    # and never below it, however long nobody checks.
    assert decayed_confidence(75, 48, False) > 45
    assert decayed_confidence(75, 120, False) > STILL_THERE_FLOOR
    assert decayed_confidence(75, 140, False) == STILL_THERE_FLOOR
    assert decayed_confidence(75, 24 * 365, False) == STILL_THERE_FLOOR
    # Rain keeps water: a week of rain barely dims it.
    assert decayed_confidence(75, 24 * 7, True) > 50
    # Votes may have left a spot below the floor already: decay never raises it.
    assert decayed_confidence(17, 100, False) == 17


def test_unconfirmed_signals_still_expire_within_hours():
    # An unconfirmed 75% anomaly drops below 15 after ~4.6 h dry, ~32 h in rain.
    assert (
        decayed_confidence(75, 4, False, unconfirmed=True)
        > 15
        > decayed_confidence(75, 5, False, unconfirmed=True)
    )
    assert (
        decayed_confidence(75, 30, True, unconfirmed=True)
        > 15
        > decayed_confidence(75, 33, True, unconfirmed=True)
    )
    assert decayed_confidence(75, 24, False, unconfirmed=True) < 1  # no floor


# ---------------------------------------------------------------- DB: anomaly detector


async def _pings(session, segment_id, speeds, minutes_ago=2):
    for v in speeds:
        await session.execute(
            text(
                "INSERT INTO user_telemetry (segment_id, recorded_speed_kmh, recorded_at) "
                "VALUES (:s, :v, NOW() - make_interval(mins => :m))"
            ),
            {"s": segment_id, "v": v, "m": minutes_ago},
        )


async def _anomaly_reports(session, segment_id):
    return (
        await session.execute(
            text(
                "SELECT severity_level, confidence_score::float, vehicle_clearance_min "
                "FROM flood_reports WHERE segment_id = :s AND source_type = 'traffic_anomaly' "
                "AND is_active"
            ),
            {"s": segment_id},
        )
    ).all()


async def test_anomaly_creates_report_when_raining(db_session):
    # Segment 4 (Tripoli Street, baseline 50) has no active report. 3 pings averaging 5 km/h.
    await db_session.execute(text("DELETE FROM user_telemetry"))
    await _pings(db_session, 4, [4.0, 5.0, 6.0])
    flagged = await run_traffic_anomaly_check(db_session, is_raining=True)
    assert flagged == [4]
    assert await _anomaly_reports(db_session, 4) == [(2, 55.0, 2)]


async def test_anomaly_skipped_when_dry(db_session):
    await db_session.execute(text("DELETE FROM user_telemetry"))
    await _pings(db_session, 4, [4.0, 5.0, 6.0])
    assert await run_traffic_anomaly_check(db_session, is_raining=False) == []
    assert await _anomaly_reports(db_session, 4) == []


async def test_anomaly_needs_three_recent_pings(db_session):
    await db_session.execute(text("DELETE FROM user_telemetry"))
    await _pings(db_session, 4, [4.0, 5.0])
    await _pings(db_session, 4, [4.0], minutes_ago=15)  # outside the 10-minute window
    assert await run_traffic_anomaly_check(db_session, is_raining=True) == []


async def test_anomaly_ignores_segments_with_active_report(db_session):
    # Segment 1 (underpass) already has active reports.
    await db_session.execute(text("DELETE FROM user_telemetry"))
    await _pings(db_session, 1, [1.0, 1.0, 1.0, 1.0])
    assert await run_traffic_anomaly_check(db_session, is_raining=True) == []


async def test_anomaly_ignores_normal_traffic(db_session):
    await db_session.execute(text("DELETE FROM user_telemetry"))
    await _pings(db_session, 4, [45.0, 48.0, 50.0])
    assert await run_traffic_anomaly_check(db_session, is_raining=True) == []


# ---------------------------------------------------------------- DB: time decay


async def _report(session, confidence, hours_ago, unconfirmed=True):
    """A report last set `hours_ago`: an unconfirmed traffic anomaly, or a crowd report."""
    return (
        await session.execute(
            text(
                """
                INSERT INTO flood_reports (segment_id, geom, severity_level, confidence_score,
                    source_type, confirmations_count, last_confirmed_at, confidence_updated_at)
                VALUES (4, ST_SetSRID(ST_MakePoint(15.0900, 32.3752), 4326), 2, :c,
                    :src, :n, NOW() - make_interval(hours => :h),
                    NOW() - make_interval(hours => :h))
                RETURNING report_id
                """
            ),
            {
                "c": confidence,
                "h": hours_ago,
                "src": "traffic_anomaly" if unconfirmed else "crowd_report",
                "n": 0 if unconfirmed else 1,
            },
        )
    ).scalar_one()


async def _state(session, report_id):
    return (
        await session.execute(
            text(
                "SELECT confidence_score::float, is_active FROM flood_reports WHERE report_id = :id"
            ),
            {"id": report_id},
        )
    ).one()


async def test_decay_expires_old_unconfirmed_signal_when_dry(db_session):
    old = await _report(db_session, 75.0, hours_ago=6)  # 75 e^-2.1 = 9.2
    fresh = await _report(db_session, 75.0, hours_ago=1)  # 75 e^-0.35 = 52.9
    result = await run_confidence_decay(db_session, is_raining=False)
    assert result["deactivated"] >= 1
    c_old, active_old = await _state(db_session, old)
    c_fresh, active_fresh = await _state(db_session, fresh)
    assert c_old == pytest.approx(75 * math.exp(-0.35 * 6), abs=0.05) and not active_old
    assert c_fresh == pytest.approx(75 * math.exp(-0.35 * 1), abs=0.05) and active_fresh


async def test_decay_keeps_same_report_while_raining(db_session):
    rid = await _report(db_session, 75.0, hours_ago=6)  # 75 e^-0.3 = 55.6
    await run_confidence_decay(db_session, is_raining=True)
    c, active = await _state(db_session, rid)
    assert c == pytest.approx(75 * math.exp(-0.05 * 6), abs=0.05) and active


async def test_crowd_spot_stays_on_the_map_at_the_floor(db_session):
    rid = await _report(db_session, 75.0, hours_ago=6, unconfirmed=False)
    stale = await _report(db_session, 75.0, hours_ago=24 * 30, unconfirmed=False)
    result = await run_confidence_decay(db_session, is_raining=False)
    c, active = await _state(db_session, rid)
    assert active and c == pytest.approx(75 * math.exp(-0.01 * 6), abs=0.05)
    c, active = await _state(db_session, stale)
    assert active and c == STILL_THERE_FLOOR  # a month unchecked: dim, but still there
    assert result["at_floor"] >= 1


async def test_repeated_decay_runs_do_not_compound(db_session):
    rid = await _report(db_session, 75.0, hours_ago=2)
    now = datetime.now(UTC)
    await run_confidence_decay(db_session, False, now=now)
    await run_confidence_decay(db_session, False, now=now)  # same instant: no extra decay
    await run_confidence_decay(db_session, False, now=now + timedelta(hours=1))
    c, _ = await _state(db_session, rid)
    assert c == pytest.approx(75 * math.exp(-0.35 * 3), abs=0.1)


# ---------------------------------------------------------------- weather poll


async def test_weather_poll_stores_and_caches(db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        assert "soil_moisture_0_to_1cm" in request.url.params["current"]
        return httpx.Response(
            200,
            json={"current": {"precipitation": 3.4, "rain": 3.1, "soil_moisture_0_to_1cm": 0.41}},
        )

    obs = await run_weather_poll(db_session, transport=httpx.MockTransport(handler))
    assert obs.is_raining and weather.cache.is_raining
    assert await weather.is_raining_now(db_session)
    weather.cache.observation = None


async def test_dry_poll_means_not_raining(db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"current": {"precipitation": 0.0, "rain": 0.0}})

    obs = await run_weather_poll(db_session, transport=httpx.MockTransport(handler))
    assert not obs.is_raining and obs.soil_moisture_m3m3 is None
    assert not await weather.is_raining_now(db_session)
    weather.cache.observation = None


# ---------------------------------------------------------------- decay across sleep gaps

T0 = datetime(2026, 12, 7, 22, 0, tzinfo=UTC)


def _h(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def test_exponent_uses_the_weather_of_each_stretch():
    spans = [RainSpan(_h(0), _h(2), True), RainSpan(_h(2), _h(5), False)]
    assert decay_exponent(_h(0), _h(5), spans, unconfirmed=True) == pytest.approx(
        0.05 * 2 + 0.35 * 3
    )
    # Clipped to [since, now].
    assert decay_exponent(_h(1), _h(3), spans, unconfirmed=True) == pytest.approx(
        0.05 * 1 + 0.35 * 1
    )


def test_unknown_time_decays_at_the_rain_rate_not_dry():
    spans = [RainSpan(_h(0), _h(1), False), RainSpan(_h(4), _h(5), False)]
    assert unknown_hours(_h(0), _h(5), spans) == pytest.approx(3)
    assert decay_exponent(_h(0), _h(5), spans, unconfirmed=True) == pytest.approx(
        0.35 * 2 + 0.05 * 3
    )
    assert decay_exponent(_h(0), _h(5), [], unconfirmed=True) == pytest.approx(0.05 * 5)
    assert decay_exponent(_h(0), _h(5), []) == pytest.approx(0.002 * 5)  # seen spot
    assert decay_exponent(
        _h(0), _h(5), [], unknown_raining=False, unconfirmed=True
    ) == pytest.approx(0.35 * 5)


def test_overlapping_spans_are_not_counted_twice():
    spans = [RainSpan(_h(0), _h(2), True), RainSpan(_h(1), _h(3), True)]
    assert unknown_hours(_h(0), _h(3), spans) == 0
    assert decay_exponent(_h(0), _h(3), spans, unconfirmed=True) == pytest.approx(0.05 * 3)


def test_overnight_rain_keeps_report_that_old_rule_retired():
    # 8 h asleep while it rained, dry when the server wakes. The old rule decayed the whole
    # gap at today's dry rate: 80 e^-2.8 = 4.9, retired. Rain all night keeps it at ~53.6.
    night = [RainSpan(_h(i), _h(i + 1), True) for i in range(8)]
    assert decayed_confidence(80, 8, False, unconfirmed=True) < 15
    assert 80 * math.exp(-decay_exponent(_h(0), _h(8), night, unconfirmed=True)) == pytest.approx(
        80 * math.exp(-0.4)
    )


def _history_handler(raining: bool, calls: list | None = None):
    """Open-Meteo hourly precipitation for every hour of the requested past_days."""

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request)
        assert request.url.params["hourly"] == "precipitation"
        days = int(request.url.params["past_days"])
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
        first = now - timedelta(days=days)
        hours = [first + timedelta(hours=i) for i in range((days + 1) * 24)]
        return httpx.Response(
            200,
            json={
                "hourly": {
                    "time": [t.strftime("%Y-%m-%dT%H:%M") for t in hours],
                    "precipitation": [2.5 if raining else 0.0 for _ in hours],
                }
            },
        )

    return handler


async def test_fetch_rain_history_parses_hourly_spans():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["past_days"] == "2"  # 9 h gap -> 1 day + 1
        return httpx.Response(
            200,
            json={
                "hourly": {
                    "time": [
                        "2026-12-07T21:00",  # covers 20-21h: before the window
                        "2026-12-07T23:00",  # 22-23h rain
                        "2026-12-08T00:00",  # 23-00h no value: unknown
                        "2026-12-08T01:00",  # 00-01h dry
                        "2026-12-08T09:00",  # starts after now
                    ],
                    "precipitation": [5.0, 1.2, None, 0.0, 3.0],
                }
            },
        )

    spans = await weather.fetch_rain_history(
        32.4, 15.1, T0, _h(9), transport=httpx.MockTransport(handler)
    )
    assert spans == [RainSpan(_h(0), _h(1), True), RainSpan(_h(2), _h(3), False)]


async def test_stored_spans_hold_only_for_the_stale_window(db_session):
    await set_weather(db_session, 3.0, minutes_ago=300)  # last poll before sleeping
    await set_weather(db_session, 0.0, minutes_ago=5)  # first poll after waking
    now = datetime.now(UTC)
    spans = await weather.stored_rain_spans(db_session, now - timedelta(hours=6), now)
    assert [s.is_raining for s in spans] == [True, False]
    assert (spans[0].end - spans[0].start) == timedelta(minutes=45)
    # The ~4 h in between are unknown, not dry.
    assert unknown_hours(now - timedelta(minutes=300), now, spans) == pytest.approx(
        (300 - 5 - 45) / 60, abs=0.02
    )


async def test_wake_after_rainy_night_backfills_and_keeps_report(db_session):
    rid = await _report(db_session, 80.0, hours_ago=8)
    await set_weather(db_session, 0.0, minutes_ago=2)  # dry right now
    calls: list = []
    now = datetime.now(UTC)
    spans = await rain_history(
        db_session, now, transport=httpx.MockTransport(_history_handler(True, calls))
    )
    assert len(calls) == 1
    await run_confidence_decay(db_session, now=now, spans=spans)
    c, active = await _state(db_session, rid)
    assert active and c == pytest.approx(80 * math.exp(-0.05 * 8), abs=0.5)


async def test_wake_after_dry_night_still_retires_unconfirmed_signal(db_session):
    rid = await _report(db_session, 80.0, hours_ago=8)
    now = datetime.now(UTC)
    spans = await rain_history(
        db_session, now, transport=httpx.MockTransport(_history_handler(False))
    )
    await run_confidence_decay(db_session, now=now, spans=spans)
    c, active = await _state(db_session, rid)
    assert not active and c == pytest.approx(80 * math.exp(-0.35 * 8), abs=0.2)


async def test_history_failure_decays_the_gap_at_the_rain_rate(db_session):
    rid = await _report(db_session, 80.0, hours_ago=8)

    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    now = datetime.now(UTC)
    spans = await rain_history(db_session, now, transport=httpx.MockTransport(down))
    await run_confidence_decay(db_session, now=now, spans=spans)
    c, active = await _state(db_session, rid)
    assert active and c == pytest.approx(80 * math.exp(-0.05 * 8), abs=0.5)


async def test_awake_server_uses_stored_polls_without_fetching(db_session):
    # Polls every 15 min cover the report's whole decay window: no history call.
    await db_session.execute(text("UPDATE flood_reports SET is_active = FALSE"))
    rid = await _report(db_session, 80.0, hours_ago=1)
    for ago in (75, 60, 45, 30, 15, 0):
        await set_weather(db_session, 0.0, minutes_ago=ago)

    def no_network(request: httpx.Request) -> httpx.Response:
        raise AssertionError("history should not be fetched")

    now = datetime.now(UTC)
    spans = await rain_history(db_session, now, transport=httpx.MockTransport(no_network))
    await run_confidence_decay(db_session, now=now, spans=spans)
    c, _ = await _state(db_session, rid)
    assert c == pytest.approx(80 * math.exp(-0.35 * 1), abs=0.3)


async def test_no_active_reports_needs_no_weather(db_session):
    await db_session.execute(text("UPDATE flood_reports SET is_active = FALSE"))
    assert await rain_history(db_session) == []
