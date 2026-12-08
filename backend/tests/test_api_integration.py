"""API tests against the seeded sample data in database/seed_sample_data.sql."""

from sqlalchemy import text

from tests.conftest import ADMIN_HEADERS, set_weather

UNDERPASS = (32.35600, 15.07000)  # (lat, lng) middle of segment 1
TRIPOLI_ST = (32.37520, 15.09000)  # segment 4, no active report


async def test_health_reports_postgis(client):
    r = await client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["postgis"].startswith("3.")


# ---------------------------------------------------------------- hazards


async def test_hazards_dry_returns_only_reports(client):
    fc = (await client.get("/api/hazards/active")).json()
    assert fc["is_raining"] is False
    assert len(fc["features"]) == 6  # active seed reports
    assert {f["properties"]["hazard_type"] for f in fc["features"]} == {"report"}


async def test_hazards_raining_adds_risky_segments(client, db_session):
    await set_weather(db_session, precipitation=4.2)
    fc = (await client.get("/api/hazards/active")).json()
    assert fc["is_raining"] is True
    segs = [f for f in fc["features"] if f["properties"]["hazard_type"] == "segment_risk"]
    # Seed: segment 1 (basin 94.5, AI 0.81) and 6 (basin 81). Segment 2 (basin 68, AI 0.42)
    # is below both cut-offs, but an operator confirmed it flooded: a known flood spot.
    assert {f["properties"]["segment_id"] for f in segs} == {1, 2, 6}
    by_id = {f["properties"]["segment_id"]: f["properties"] for f in segs}
    assert by_id[2]["risk_reason"] == "known_flood" and by_id[2]["known_flood_count"] == 1
    assert all(f["geometry"]["type"] == "LineString" for f in segs)


async def test_hazards_stale_rain_does_not_count(client, db_session):
    await set_weather(db_session, precipitation=4.2, minutes_ago=120)
    fc = (await client.get("/api/hazards/active")).json()
    assert fc["is_raining"] is False


async def test_hazards_vehicle_tier_filter(client, db_session):
    await set_weather(db_session, precipitation=2.0)
    everything = (await client.get("/api/hazards/active")).json()["features"]
    sedan = (await client.get("/api/hazards/active?vehicle_tier=1")).json()["features"]
    truck = (await client.get("/api/hazards/active?vehicle_tier=3")).json()["features"]
    reports = lambda fs: [f for f in fs if f["properties"]["hazard_type"] == "report"]  # noqa: E731
    assert len(reports(truck)) < len(reports(sedan)) < len(reports(everything))
    assert all(f["properties"]["severity_level"] == 3 for f in reports(truck))
    # Segment hazards are shown to every tier.
    assert len(truck) - len(reports(truck)) == 3


# ---------------------------------------------------------------- reports


async def test_report_snaps_within_50m_and_maps_tier(client):
    lat, lng = UNDERPASS
    r = await client.post(
        "/api/reports",
        json={"lat": lat + 0.0003, "lng": lng, "severity_level": 2},  # ~33 m off
    )
    assert r.status_code == 201, r.text
    rep = r.json()
    assert rep["segment_id"] == 1
    assert rep["confidence_score"] == 75.0
    assert rep["vehicle_clearance_min"] == 2
    assert rep["source_type"] == "crowd_report"


async def test_report_beyond_50m_is_unlinked(client):
    lat, lng = UNDERPASS
    r = await client.post(
        "/api/reports", json={"lat": lat + 0.001, "lng": lng, "severity_level": 3}
    )
    assert r.status_code == 201
    assert r.json()["segment_id"] is None
    assert r.json()["vehicle_clearance_min"] == 3


async def test_verify_confirm_and_deny(client):
    lat, lng = TRIPOLI_ST
    rid = (
        await client.post("/api/reports", json={"lat": lat, "lng": lng, "severity_level": 1})
    ).json()["report_id"]

    r = await client.post(f"/api/reports/{rid}/verify", json={"action": "confirm"})
    assert r.json()["confidence_score"] == 90.0
    r = await client.post(f"/api/reports/{rid}/verify", json={"action": "confirm"})
    assert r.json()["confidence_score"] == 100.0  # capped

    for expected in (75.0, 50.0, 25.0):
        r = await client.post(f"/api/reports/{rid}/verify", json={"action": "deny"})
        assert r.json()["confidence_score"] == expected and r.json()["is_active"]
    r = await client.post(f"/api/reports/{rid}/verify", json={"action": "deny"})
    assert r.json()["confidence_score"] == 0.0 and r.json()["is_active"] is False

    r = await client.post(f"/api/reports/{rid}/verify", json={"action": "confirm"})
    assert r.status_code == 409


async def test_verify_unknown_report_and_bad_action(client):
    r = await client.post(
        "/api/reports/00000000-0000-0000-0000-000000000000/verify", json={"action": "confirm"}
    )
    assert r.status_code == 404
    r = await client.post(
        "/api/reports/00000000-0000-0000-0000-000000000000/verify", json={"action": "maybe"}
    )
    assert r.status_code == 422


# ---------------------------------------------------------------- telemetry


async def test_telemetry_matches_nearest_segment(client, db_session):
    lat, lng = UNDERPASS
    r = await client.post("/api/telemetry", json={"lat": lat, "lng": lng, "speed_kmh": 7.5})
    assert r.status_code == 202
    assert r.json() == {"matched": True, "segment_id": 1}
    n = (
        await db_session.execute(
            text(
                "SELECT COUNT(*) FROM user_telemetry WHERE segment_id = 1 "
                "AND recorded_speed_kmh = 7.5 AND recorded_at > NOW() - interval '1 minute'"
            )
        )
    ).scalar_one()
    assert n == 1


async def test_telemetry_far_from_roads_is_dropped(client):
    r = await client.post("/api/telemetry", json={"lat": 0, "lng": 0, "speed_kmh": 30})
    assert r.json() == {"matched": False, "segment_id": None}


# ---------------------------------------------------------------- admin


async def test_admin_requires_key(client):
    assert (await client.get("/api/admin/overview")).status_code == 401
    r = await client.get("/api/admin/overview", headers={"X-Admin-Key": "wrong"})
    assert r.status_code == 401


async def test_admin_overview(client, db_session):
    await set_weather(db_session, precipitation=1.5)
    r = await client.get("/api/admin/overview", headers=ADMIN_HEADERS)
    assert r.status_code == 200, r.text
    o = r.json()
    assert o["is_raining"] is True and o["weather"]["soil_moisture_m3m3"] == 0.35
    assert len(o["active_reports"]["features"]) == 6
    assert [f["properties"]["source_type"] for f in o["traffic_anomalies"]["features"]] == [
        "traffic_anomaly"
    ]
    high = {f["properties"]["segment_id"] for f in o["high_probability_segments"]["features"]}
    assert high == {1, 6}
    # Segment 1 was field-checked 25 minutes ago, so only 6 still needs verification.
    queue = [f["properties"]["segment_id"] for f in o["needs_verification_segments"]["features"]]
    assert queue == [6]
    assert len(o["recent_verifications"]) == 8
    assert o["stats"] == {
        "rainfall_mm_h": 1.5,
        "active_hazards": 6,
        "unverified_ai_alerts": 2,
        "ground_truth_samples": 8,
        "samples_ready_for_training": 8,
    }


async def test_admin_overview_without_fresh_weather(client):
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    assert o["weather"] is None and o["stats"]["rainfall_mm_h"] is None


async def test_field_verify_flooded_confirms_anomaly_and_clears_queue(client):
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 6, "actual_verified_state": True},
    )
    assert r.status_code == 201
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={
            "segment_id": 1,
            "report_id": "a1f0c3e2-0003-4c1a-9b11-000000000003",
            "actual_verified_state": True,
        },
    )
    assert r.status_code == 201
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    assert o["traffic_anomalies"]["features"] == []  # confirmed now
    assert o["needs_verification_segments"]["features"] == []
    assert o["stats"]["unverified_ai_alerts"] == 0
    assert o["stats"]["ground_truth_samples"] == 10


async def test_force_close_report(client):
    rid = "a1f0c3e2-0005-4c1a-9b11-000000000005"
    r = await client.post(f"/api/admin/reports/{rid}/close", headers=ADMIN_HEADERS)
    assert r.status_code == 200 and r.json()["is_active"] is False
    fc = (await client.get("/api/hazards/active")).json()
    assert rid not in {f["properties"].get("report_id") for f in fc["features"]}
    r = await client.post(
        "/api/admin/reports/00000000-0000-0000-0000-000000000000/close", headers=ADMIN_HEADERS
    )
    assert r.status_code == 404
    r = await client.post(f"/api/admin/reports/{rid}/close")
    assert r.status_code == 401


async def test_verification_history_paging(client):
    page = (
        await client.get("/api/admin/verifications?limit=3&offset=0", headers=ADMIN_HEADERS)
    ).json()
    assert page["total"] == 8 and len(page["items"]) == 3
    times = [v["verified_at"] for v in page["items"]]
    assert times == sorted(times, reverse=True)
    seg = (await client.get("/api/admin/verifications?segment_id=1", headers=ADMIN_HEADERS)).json()
    assert seg["total"] == 2


async def test_field_verify_false_alarm_closes_segment_reports(client, db_session):
    await set_weather(db_session, precipitation=0.8)
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 1, "actual_verified_state": False, "verified_by": "pytest"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert len(body["closed_report_ids"]) == 3 and body["updated_report_ids"] == []
    v = body["verification"]
    assert v["ready_for_training"] is True
    assert v["predicted_risk_score"] == 81.0  # from ai_flood_probability 0.810
    assert v["precipitation_1h_mm"] == 0.8  # from the latest weather observation
    active = (
        await db_session.execute(
            text("SELECT COUNT(*) FROM flood_reports WHERE segment_id = 1 AND is_active")
        )
    ).scalar_one()
    assert active == 0


async def test_field_verify_flooded_confirms_one_report(client, db_session):
    rid = "a1f0c3e2-0004-4c1a-9b11-000000000004"  # Corniche seafront, confidence 70
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={
            "segment_id": 2,
            "report_id": rid,
            "actual_verified_state": True,
            "precipitation_1h_mm": 20,
            "precipitation_24h_mm": 75,
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["updated_report_ids"] == [rid]
    c = (
        await db_session.execute(
            text("SELECT confidence_score FROM flood_reports WHERE report_id = :id"), {"id": rid}
        )
    ).scalar_one()
    assert c == 100


async def test_field_verify_validation(client):
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": 999999, "actual_verified_state": True},
    )
    assert r.status_code == 404
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={
            "segment_id": 3,
            "report_id": "a1f0c3e2-0004-4c1a-9b11-000000000004",
            "actual_verified_state": True,
        },
    )
    assert r.status_code == 422
