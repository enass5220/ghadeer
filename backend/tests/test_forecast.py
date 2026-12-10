"""Forecast flood risk, the field-check list, and automatic retraining after a storm."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text

from services import ml_predictor, scheduler, weather
from services.scheduler import run_auto_retrain, run_forecast, should_auto_retrain
from services.weather import ForecastHour, RainForecast, forecast_hours
from tests.conftest import ADMIN_HEADERS, set_weather
from tests.test_ml_predictor import model_dir, trained_model  # noqa: F401 - fixtures

NOW = datetime(2026, 12, 8, 10, 20, tzinfo=UTC)


def _hourly(start: datetime, rain: list[float], soil: float | None = 0.4) -> dict:
    return {
        "time": [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(len(rain))],
        "precipitation": rain,
        "soil_moisture_0_to_1cm": [soil] * len(rain),
    }


# ---------------------------------------------------------------- pure: forecast hours


def test_forecast_hours_cover_now_to_horizon_with_past_rain_in_totals():
    start = NOW.replace(minute=0) - timedelta(hours=24)  # a day of history first
    rain = [0.0] * 72
    rain[23] = 5.0  # an hour before now
    rain[30] = 8.0  # 6 hours ahead
    rain[31] = 2.0
    hours = forecast_hours(_hourly(start, rain), NOW, horizon_hours=24)
    assert hours[0].at == NOW.replace(minute=0)
    assert hours[-1].at == NOW.replace(minute=0) + timedelta(hours=24)
    assert len(hours) == 25
    now_h = hours[0]
    assert now_h.precipitation_1h_mm == 0 and now_h.precipitation_3h_mm == 5.0
    assert now_h.precipitation_24h_mm == 5.0  # yesterday's shower still counts
    h7 = next(h for h in hours if h.at == NOW.replace(minute=0) + timedelta(hours=7))
    assert (h7.precipitation_1h_mm, h7.precipitation_3h_mm, h7.precipitation_24h_mm) == (
        2.0,
        10.0,
        15.0,
    )
    assert h7.soil_moisture_m3m3 == 0.4


def test_forecast_summary():
    def hour(h: int, p1: float) -> ForecastHour:
        return ForecastHour(NOW + timedelta(hours=h), p1, p1, p1, None)

    fc = RainForecast(NOW, [hour(0, 0), hour(1, 0), hour(2, 3.0), hour(3, 7.5), hour(4, 1.0)])
    assert fc.total_mm == 11.5
    assert fc.peak.at == NOW + timedelta(hours=3)
    assert fc.first_rain_at == NOW + timedelta(hours=2)
    assert len(fc.wet_hours) == 3
    dry = RainForecast(NOW, [hour(0, 0), hour(1, 0)])
    assert dry.peak is None and dry.first_rain_at is None and dry.wet_hours == []


@pytest.mark.parametrize(
    ("ready", "raining", "soon", "since", "expected"),
    [
        (3, False, False, 30.0, True),
        (3, False, False, None, True),  # never retrained
        (2, False, False, 30.0, False),  # too few new checks
        (3, True, False, 30.0, False),  # still raining
        (3, False, True, 30.0, False),  # more rain on the way
        (3, False, False, 5.0, False),  # retrained 5 h ago
    ],
)
def test_should_auto_retrain(ready, raining, soon, since, expected):
    assert should_auto_retrain(ready, raining, soon, since, 3, 12.0) is expected


# ---------------------------------------------------------------- DB: forecast scoring


def _forecast_transport(rain_ahead: dict[int, float], now: datetime) -> httpx.MockTransport:
    start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=24)
    rain = [0.0] * 96
    for h, mm in rain_ahead.items():
        rain[24 + h] = mm

    def handler(request: httpx.Request) -> httpx.Response:
        assert "soil_moisture_0_to_1cm" in request.url.params["hourly"]
        return httpx.Response(200, json={"hourly": _hourly(start, rain, 0.45)})

    return httpx.MockTransport(handler)


async def _forecast(session) -> dict[int, tuple[float, datetime | None]]:
    rows = await session.execute(
        text(
            "SELECT segment_id, forecast_flood_probability::float, forecast_peak_at "
            "FROM road_segments"
        )
    )
    return {r[0]: (r[1], r[2]) for r in rows.all()}


async def test_storm_forecast_scores_roads_before_the_rain(trained_model, db_session):  # noqa: F811
    now = datetime.now(UTC)
    storm = {5: 20.0, 6: 40.0, 7: 25.0}  # a cloudburst 5-7 hours ahead
    fc = await run_forecast(db_session, now, transport=_forecast_transport(storm, now))
    assert fc.peak.precipitation_1h_mm == 40.0
    scores = await _forecast(db_session)
    p_underpass, peak_at = scores[1]
    assert p_underpass > 0.5
    assert peak_at is not None and peak_at > now + timedelta(hours=4)
    assert scores[5][0] < p_underpass  # the raised ring road is safer than the underpass
    stored = await weather.latest_forecast(db_session)
    assert stored["peak_1h_mm"] == 40.0 and stored["segments_scored"] == 6
    assert stored["wet_hours"] >= 3


async def test_storm_forecast_snapshot_once_an_hour(trained_model, db_session):  # noqa: F811
    now = datetime.now(UTC)
    for _ in range(2):  # the second run within the hour is not logged again
        await run_forecast(db_session, now, transport=_forecast_transport({5: 30.0}, now))
    runs = (
        await db_session.execute(
            text(
                "SELECT run_id, segments_count, rain FROM storm_snapshot_runs "
                "WHERE phase = 'forecast'"
            )
        )
    ).all()
    assert len(runs) == 1 and runs[0][1] == 6 and runs[0][2]["peak_mm_h"] == 30.0
    logged = dict(
        (
            await db_session.execute(
                text("SELECT segment_id, probability::float FROM storm_snapshot_scores")
            )
        ).all()
    )
    assert logged == {k: v[0] for k, v in (await _forecast(db_session)).items()}


async def test_dry_forecast_resets_forecast_scores(trained_model, db_session):  # noqa: F811
    await db_session.execute(
        text("UPDATE road_segments SET forecast_flood_probability = 0.9, forecast_peak_at = NOW()")
    )
    now = datetime.now(UTC)
    await run_forecast(db_session, now, transport=_forecast_transport({}, now))
    assert all(p == 0 and at is None for p, at in (await _forecast(db_session)).values())
    assert (await weather.latest_forecast(db_session))["total_mm"] == 0
    # Next dry run: the model is not run and no road is rewritten.
    later = now + timedelta(hours=1)
    await run_forecast(db_session, later, transport=_forecast_transport({}, later))
    assert (await weather.latest_forecast(db_session))["segments_scored"] == 0


async def test_no_model_keeps_previous_forecast_scores(model_dir, db_session):  # noqa: F811
    await db_session.execute(text("UPDATE road_segments SET forecast_flood_probability = 0.3"))
    now = datetime.now(UTC)
    await run_forecast(db_session, now, transport=_forecast_transport({3: 10.0}, now))
    assert {p for p, _ in (await _forecast(db_session)).values()} == {0.3}


# ---------------------------------------------------------------- API: drivers and operators


async def _set_forecast(session, segment_id: int, p: float, peak_in_hours: float) -> None:
    await session.execute(
        text(
            "UPDATE road_segments SET forecast_flood_probability = :p, "
            "forecast_peak_at = NOW() + make_interval(secs => :s) WHERE segment_id = :id"
        ),
        {"p": p, "s": peak_in_hours * 3600, "id": segment_id},
    )


def _segments(fc: dict) -> dict[int, dict]:
    return {
        f["properties"]["segment_id"]: f["properties"]
        for f in fc["features"]
        if f["properties"]["hazard_type"] == "segment_risk"
    }


async def test_drivers_see_high_forecast_risk_while_dry(client, db_session):
    await _set_forecast(db_session, 4, 0.82, peak_in_hours=6)  # possible flooding
    await _set_forecast(db_session, 5, 0.40, peak_in_hours=6)  # too uncertain for drivers
    await _set_forecast(db_session, 3, 0.95, peak_in_hours=-5)  # storm long gone
    fc = (await client.get("/api/hazards/active")).json()
    assert fc["is_raining"] is False
    segs = _segments(fc)
    assert set(segs) == {4}
    assert segs[4]["risk_reason"] == "forecast"
    assert segs[4]["forecast_flood_probability"] == 0.82
    assert segs[4]["forecast_peak_at"] is not None


async def test_raining_feed_keeps_basins_and_adds_forecast(client, db_session):
    await set_weather(db_session, precipitation=3.0)
    await _set_forecast(db_session, 4, 0.75, peak_in_hours=1)
    segs = _segments((await client.get("/api/hazards/active")).json())
    assert set(segs) == {1, 2, 4, 6}
    assert segs[1]["risk_reason"] == "basin" and segs[4]["risk_reason"] == "forecast"


async def test_field_check_list_ranks_forecast_risk(client, db_session):
    await _set_forecast(db_session, 4, 0.55, peak_in_hours=3)
    await _set_forecast(db_session, 3, 0.30, peak_in_hours=8)
    await _set_forecast(db_session, 5, 0.05, peak_in_hours=8)  # below the list's floor
    await _set_forecast(db_session, 1, 0.90, peak_in_hours=3)  # checked 25 min ago (seed)
    await _set_forecast(db_session, 2, 0.80, peak_in_hours=-4)  # forecast expired
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    items = [f["properties"] for f in o["field_check_segments"]["features"]]
    assert [i["segment_id"] for i in items] == [4, 3]
    assert items[0]["risk"] == 0.55
    assert o["forecast"] is None  # no forecast run stored in this test


async def test_field_check_list_uses_live_score_while_raining(client, db_session):
    await set_weather(db_session, precipitation=5.0)
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    ids = [f["properties"]["segment_id"] for f in o["field_check_segments"]["features"]]
    # Seed live scores: 6 (0.74), 2 (0.42), 3 (0.27); 1 was checked 25 min ago.
    assert ids == [6, 2, 3]


async def test_flooded_check_on_unreported_road_warns_drivers(client, db_session):
    await _set_forecast(db_session, 4, 0.55, peak_in_hours=2)
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 4, "actual_verified_state": True, "severity_level": 3},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["verification"]["predicted_risk_score"] == 55.0
    assert len(body["updated_report_ids"]) == 1
    fc = (await client.get("/api/hazards/active")).json()
    new = [f for f in fc["features"] if f["properties"].get("segment_id") == 4]
    assert len(new) == 1
    p = new[0]["properties"]
    assert p["hazard_type"] == "report" and p["severity_level"] == 3
    assert p["source_type"] == "ai_prediction" and p["confirmations_count"] == 1
    # The road leaves the field-check list for the cooldown.
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    assert 4 not in [f["properties"]["segment_id"] for f in o["field_check_segments"]["features"]]


async def _report_count(session, segment_id: int) -> int:
    return (
        await session.execute(
            text("SELECT COUNT(*) FROM flood_reports WHERE segment_id = :id"), {"id": segment_id}
        )
    ).scalar_one()


async def test_clear_check_creates_no_report(client, db_session):
    before = await _report_count(db_session, 4)
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 4, "actual_verified_state": False},
    )
    assert r.status_code == 201
    assert await _report_count(db_session, 4) == before


async def test_refresh_forecast_endpoint(client, monkeypatch):
    async def fake_fetch(lat, lon, now=None, transport=None, horizon_hours=24):
        now = now or datetime.now(UTC)
        hours = [ForecastHour(now + timedelta(hours=2), 6.0, 6.0, 6.0, 0.3)]
        return RainForecast(now, hours)

    monkeypatch.setattr(weather, "fetch_rain_forecast", fake_fetch)
    r = await client.post("/api/admin/forecast/refresh", headers=ADMIN_HEADERS)
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["peak_1h_mm"] == 6.0 and f["wet_hours"] == 1 and f["is_stale"] is False
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    assert o["forecast"]["peak_1h_mm"] == 6.0


async def test_refresh_forecast_reports_an_outage(client, monkeypatch):
    async def down(*args, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(weather, "fetch_rain_forecast", down)
    r = await client.post("/api/admin/forecast/refresh", headers=ADMIN_HEADERS)
    assert r.status_code == 502


# ---------------------------------------------------------------- automatic retraining


async def _queue_checks(session, n: int) -> None:
    await session.execute(text("UPDATE ai_field_verifications SET trained_at = NOW()"))
    for _ in range(n):
        await session.execute(
            text(
                "INSERT INTO ai_field_verifications (segment_id, actual_verified_state, "
                "ready_for_training) VALUES (4, FALSE, TRUE)"
            )
        )


async def test_auto_retrain_after_the_storm(db_session, monkeypatch):
    calls = []

    async def fake_retrain():
        calls.append(1)
        return {"training_samples_count": 10, "f1_score": 0.5}, ""

    async def fake_save(session):
        return 1

    monkeypatch.setattr(ml_predictor, "retrain", fake_retrain)
    monkeypatch.setattr(ml_predictor, "save_model_to_db", fake_save)
    monkeypatch.setattr(scheduler, "_hours_since_trained", lambda now: 48.0)

    await _queue_checks(db_session, 2)
    assert await run_auto_retrain(db_session) is False  # not enough new checks
    await _queue_checks(db_session, 3)
    await set_weather(db_session, precipitation=2.0)
    assert await run_auto_retrain(db_session) is False  # still raining
    await db_session.execute(text("DELETE FROM weather_observations"))
    assert await run_auto_retrain(db_session) is True
    assert calls == [1]


async def test_outdated_stored_model_is_retrained_without_new_checks(db_session, monkeypatch):
    calls = []

    async def fake_retrain():
        calls.append(1)
        return {}, ""

    async def fake_save(session):
        return 1

    monkeypatch.setattr(ml_predictor, "retrain", fake_retrain)
    monkeypatch.setattr(ml_predictor, "save_model_to_db", fake_save)
    monkeypatch.setattr(scheduler, "_hours_since_trained", lambda now: 1.0)  # baked at deploy
    monkeypatch.setattr(ml_predictor, "stored_model_outdated", True)
    await _queue_checks(db_session, 0)
    assert await run_auto_retrain(db_session) is True
    assert calls == [1] and ml_predictor.stored_model_outdated is False
