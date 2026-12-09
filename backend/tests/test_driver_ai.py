"""The driver app's AI risk layer and drivers' answers on AI-flagged roads."""

from sqlalchemy import text

from tests.conftest import set_weather
from tests.test_api_integration import UNDERPASS
from tests.test_forecast import _set_forecast


async def _ai_risk(client) -> dict[int, dict]:
    fc = (await client.get("/api/hazards/ai-risk")).json()
    return {f["properties"]["segment_id"]: f["properties"] for f in fc["features"]}


async def _midpoint(client, segment_id: int) -> tuple[float, float]:
    segs = (await client.get("/api/segments")).json()["features"]
    coords = next(f for f in segs if f["properties"]["segment_id"] == segment_id)["geometry"]
    lng, lat = coords["coordinates"][len(coords["coordinates"]) // 2]
    return lat, lng


async def test_ai_risk_shows_forecast_while_dry_and_flags_confirmed_roads(client, db_session):
    await _set_forecast(db_session, 4, 0.50, peak_in_hours=3)
    await _set_forecast(db_session, 5, 0.05, peak_in_hours=3)  # below the floor
    await _set_forecast(db_session, 3, 0.90, peak_in_hours=-5)  # storm long gone
    risk = await _ai_risk(client)
    assert set(risk) == {4}
    assert risk[4]["hazard_type"] == "ai_risk"
    assert risk[4]["forecast_risk"] == 0.5 and risk[4]["now_risk"] == 0.0
    assert risk[4]["confirmed"] is False
    assert "admin_notes" not in risk[4] and "last_verified_at" not in risk[4]

    lat, lng = await _midpoint(client, 4)
    r = await client.post(
        "/api/reports", json={"lat": lat, "lng": lng, "severity_level": 2, "segment_id": 4}
    )
    assert r.status_code == 201 and r.json()["segment_id"] == 4
    assert (await _ai_risk(client))[4]["confirmed"] is True


async def test_ai_risk_adds_the_live_score_while_raining(client, db_session):
    await set_weather(db_session, precipitation=5.0)
    ids = list(await _ai_risk(client))
    # Seed live scores: 1 (0.81), 6 (0.74), 2 (0.42), 3 (0.27)
    assert ids[:4] == [1, 6, 2, 3]


async def test_report_links_the_confirmed_road_only_within_snap_distance(client):
    lat, lng = UNDERPASS
    r = await client.post(
        "/api/reports", json={"lat": lat, "lng": lng, "severity_level": 1, "segment_id": 4}
    )
    assert r.json()["segment_id"] == 1  # road 4 is far away: the nearest road is used


async def test_segment_feedback_is_stored_with_the_ai_risk(client, db_session):
    await _set_forecast(db_session, 4, 0.60, peak_in_hours=2)
    r = await client.post("/api/segments/4/feedback", json={"action": "dry"})
    assert r.status_code == 201, r.text
    assert r.json()["segment_id"] == 4 and r.json()["action"] == "dry"
    row = (
        await db_session.execute(
            text("SELECT action, predicted_risk::float AS p FROM driver_ai_feedback")
        )
    ).one()
    assert row.action == "dry" and row.p == 0.6

    assert (
        await client.post("/api/segments/999999/feedback", json={"action": "deny"})
    ).status_code == 404
    assert (
        await client.post("/api/segments/4/feedback", json={"action": "maybe"})
    ).status_code == 422


async def test_dry_lowers_confidence_without_counting_a_denial(client):
    lat, lng = UNDERPASS
    rid = (
        await client.post("/api/reports", json={"lat": lat, "lng": lng, "severity_level": 2})
    ).json()["report_id"]
    r = (await client.post(f"/api/reports/{rid}/verify", json={"action": "dry"})).json()
    assert r["confidence_score"] == 50.0 and r["denials_count"] == 0
    r = (await client.post(f"/api/reports/{rid}/verify", json={"action": "deny"})).json()
    assert r["confidence_score"] == 25.0 and r["denials_count"] == 1
