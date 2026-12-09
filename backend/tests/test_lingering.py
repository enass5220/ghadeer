"""Standing water that lingers after rain: 72 h rain, slow decay, re-checks, known spots."""

import math
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from services.scheduler import decayed_confidence, run_confidence_decay, run_forecast
from services.weather import forecast_hours
from tests.conftest import ADMIN_HEADERS
from tests.test_forecast import _forecast, _hourly
from tests.test_ml_predictor import model_dir, trained_model  # noqa: F401 - fixtures


def test_standing_water_fades_slower_than_a_crowd_report_and_never_vanishes():
    assert decayed_confidence(100, 6, False, unconfirmed=True) < 15  # an anomaly: hours
    crowd = decayed_confidence(100, 72, False)
    standing = decayed_confidence(100, 72, False, standing=True)
    assert standing > crowd > 40  # three dry days: both still clearly there
    assert decayed_confidence(100, 24 * 60, False, standing=True) == 20  # floor, not gone


def test_forecast_hours_carry_72h_rain_and_stay_wet_after_a_storm():
    now = datetime(2026, 12, 8, 10, 20, tzinfo=UTC)
    start = now.replace(minute=0) - timedelta(hours=72)
    rain = [0.0] * 120
    rain[24] = 30.0  # two days ago, then dry
    hours = forecast_hours(_hourly(start, rain), now)
    assert hours[0].precipitation_24h_mm == 0 and hours[0].precipitation_72h_mm == 30.0
    assert hours[0].is_wet  # water may still stand
    assert not hours[-1].is_wet  # by tomorrow the storm is more than 3 days old


async def test_roads_still_score_two_days_after_a_storm(trained_model, db_session):  # noqa: F811
    now = datetime.now(UTC)
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=72)
    rain = [0.0] * 144
    for h in range(20, 26):  # a heavy storm ~2 days ago
        rain[h] = 25.0

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hourly": _hourly(start, rain, 0.4)})

    fc = await run_forecast(db_session, now, transport=httpx.MockTransport(handler))
    assert fc.wet_hours and fc.total_mm == 0  # no rain ahead, but water may still stand
    scores = await _forecast(db_session)
    assert scores[1][0] > scores[5][0]  # the underpass, not the raised ring road
    assert scores[1][0] > 0.05


async def _report(session, segment_id: int) -> dict:
    row = (
        (
            await session.execute(
                text(
                    "SELECT report_id, severity_level, field_verified_at, is_active, "
                    "confidence_score::float AS c FROM flood_reports "
                    "WHERE segment_id = :id ORDER BY created_at DESC LIMIT 1"
                ),
                {"id": segment_id},
            )
        )
        .mappings()
        .one()
    )
    return dict(row)


async def _known(session, segment_id: int) -> int:
    return (
        await session.execute(
            text("SELECT known_flood_count FROM road_segments WHERE segment_id = :id"),
            {"id": segment_id},
        )
    ).scalar_one()


async def test_flooded_check_marks_standing_water_and_a_known_spot(client, db_session):
    before = await _known(db_session, 4)
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 4, "actual_verified_state": True},
    )
    assert r.status_code == 201
    rep = await _report(db_session, 4)
    assert rep["field_verified_at"] is not None and rep["severity_level"] == 2
    assert await _known(db_session, 4) == before + 1
    # Known flood spots show to drivers like chronic basins while it rains.
    segs = (await client.get("/api/segments")).json()["features"]
    assert (
        next(f for f in segs if f["properties"]["segment_id"] == 4)["properties"][
            "known_flood_count"
        ]
        == before + 1
    )


async def test_flooded_check_updates_depth_of_existing_report(client, db_session):
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 3, "actual_verified_state": True, "severity_level": 3},
    )
    assert r.status_code == 201
    rep = await _report(db_session, 3)
    assert rep["severity_level"] == 3 and rep["c"] == 100


async def test_confirmed_water_survives_a_dry_day_and_returns_for_recheck(client, db_session):
    await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 4, "actual_verified_state": True},
    )
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    assert 4 not in [f["properties"]["segment_id"] for f in o["recheck_segments"]["features"]]

    # 24 dry hours later the water is still on the map, and back on the operator's list.
    now = datetime.now(UTC) + timedelta(hours=24)
    await db_session.execute(
        text(
            "UPDATE flood_reports SET field_verified_at = NOW() - interval '24 hours', "
            "last_confirmed_at = NOW() - interval '24 hours' WHERE segment_id = 4"
        )
    )
    await run_confidence_decay(db_session, is_raining=False, now=now)
    rep = await _report(db_session, 4)
    assert rep["is_active"] and rep["c"] == pytest.approx(100 * math.exp(-0.005 * 24), abs=0.5)
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    items = {
        f["properties"]["segment_id"]: f["properties"] for f in o["recheck_segments"]["features"]
    }
    assert 4 in items and items[4]["active_reports"] == 1

    # A Clear check drains it.
    await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 4, "actual_verified_state": False},
    )
    assert not (await _report(db_session, 4))["is_active"]
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    assert 4 not in [f["properties"]["segment_id"] for f in o["recheck_segments"]["features"]]
