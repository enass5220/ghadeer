"""Traffic anomaly trigger, exponential time decay, and the weather poll."""

import math
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from services import weather
from services.scheduler import (
    decayed_confidence,
    is_traffic_anomaly,
    run_confidence_decay,
    run_traffic_anomaly_check,
    run_weather_poll,
)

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
    assert decayed_confidence(80, 10, True) == pytest.approx(80 * math.exp(-0.5))
    assert decayed_confidence(80, 10, False) == pytest.approx(80 * math.exp(-3.5))


def test_decay_dry_expires_within_hours_but_rain_keeps_reports():
    # A fresh 75-confidence report drops below 15 after ~4.6 h dry, ~32 h in rain.
    assert decayed_confidence(75, 4, False) > 15 > decayed_confidence(75, 5, False)
    assert decayed_confidence(75, 30, True) > 15 > decayed_confidence(75, 33, True)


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


async def _report(session, confidence, hours_ago):
    return (
        await session.execute(
            text(
                """
                INSERT INTO flood_reports (segment_id, geom, severity_level, confidence_score,
                    source_type, last_confirmed_at, confidence_updated_at)
                VALUES (4, ST_SetSRID(ST_MakePoint(15.0900, 32.3752), 4326), 2, :c,
                    'crowd_report', NOW() - make_interval(hours => :h),
                    NOW() - make_interval(hours => :h))
                RETURNING report_id
                """
            ),
            {"c": confidence, "h": hours_ago},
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


async def test_decay_expires_old_report_when_dry(db_session):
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
