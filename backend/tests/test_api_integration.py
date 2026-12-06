"""Runs against the seeded sample data in database/seed_sample_data.sql."""

UNDERPASS = (-95.37455, 29.74490)  # middle of segment 1


async def test_health_reports_postgis(client):
    r = await client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["postgis"].startswith("3.")


async def test_segments_geojson(client):
    r = await client.get("/api/segments")
    assert r.status_code == 200
    fc = r.json()
    assert fc["type"] == "FeatureCollection"
    assert len(fc["features"]) >= 6
    underpass = next(f for f in fc["features"] if f["properties"]["segment_id"] == 1)
    assert underpass["geometry"]["type"] == "LineString"
    assert underpass["properties"]["basin_risk_score"] > 90


async def test_segments_bbox_and_probability_filter(client):
    r = await client.get("/api/segments", params={"min_probability": 0.5})
    ids = {f["properties"]["segment_id"] for f in r.json()["features"]}
    assert ids == {1, 6}
    r = await client.get("/api/segments", params={"bbox": "-95.38,29.74,-95.37,29.75"})
    assert {f["properties"]["segment_id"] for f in r.json()["features"]} == {1}


async def test_active_reports_near_underpass(client):
    lon, lat = UNDERPASS
    r = await client.get("/api/reports/active", params={"lon": lon, "lat": lat, "radius_m": 300})
    feats = r.json()["features"]
    assert feats and all(f["properties"]["segment_id"] == 1 for f in feats)
    assert all(f["properties"]["is_active"] for f in feats)


async def test_vehicle_clearance_filter(client):
    everything = (await client.get("/api/reports/active")).json()
    sedan = (await client.get("/api/reports/active", params={"vehicle_clearance": 1})).json()
    truck = (await client.get("/api/reports/active", params={"vehicle_clearance": 3})).json()
    assert len(everything["features"]) == 6  # all active seed reports
    assert len(truck["features"]) < len(sedan["features"]) < len(everything["features"])
    assert all(f["properties"]["severity_level"] == 3 for f in truck["features"])


async def test_create_report_snaps_to_segment_and_vote(client):
    lon, lat = UNDERPASS
    r = await client.post(
        "/api/reports",
        json={"lon": lon + 0.00005, "lat": lat, "severity_level": 2, "vehicle_clearance_min": 2},
    )
    assert r.status_code == 201, r.text
    report = r.json()
    assert report["segment_id"] == 1
    assert report["source_type"] == "crowd_report"

    r = await client.post(f"/api/reports/{report['report_id']}/vote", json={"confirm": True})
    assert r.json()["confirmations_count"] == 2
    for _ in range(5):  # retired once denials reach confirmations + 3
        r = await client.post(f"/api/reports/{report['report_id']}/vote", json={"confirm": False})
    assert r.json()["is_active"] is False


async def test_report_far_from_roads_has_no_segment(client):
    r = await client.post("/api/reports", json={"lon": 0, "lat": 0, "severity_level": 1})
    assert r.status_code == 201
    assert r.json()["segment_id"] is None


async def test_verifications_roundtrip(client):
    r = await client.get("/api/verifications", params={"segment_id": 1})
    assert len(r.json()) >= 2
    r = await client.post(
        "/api/verifications",
        json={
            "segment_id": 3,
            "predicted_risk_score": 40,
            "actual_verified_state": False,
            "verified_by": "pytest",
        },
    )
    assert r.status_code == 201, r.text
    r = await client.post(
        "/api/verifications", json={"segment_id": 999999, "actual_verified_state": True}
    )
    assert r.status_code == 422
