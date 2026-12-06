async def test_segments_geojson_and_filters(client):
    fc = (await client.get("/api/segments")).json()
    assert len(fc["features"]) >= 6
    r = await client.get("/api/segments", params={"min_probability": 0.5})
    assert {f["properties"]["segment_id"] for f in r.json()["features"]} == {1, 6}
    r = await client.get("/api/segments", params={"bbox": "15.065,32.352,15.075,32.360"})
    assert {f["properties"]["segment_id"] for f in r.json()["features"]} == {1}
