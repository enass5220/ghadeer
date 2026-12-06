async def test_segments_geojson_and_filters(client):
    fc = (await client.get("/api/segments")).json()
    assert len(fc["features"]) >= 6
    r = await client.get("/api/segments", params={"min_probability": 0.5})
    assert {f["properties"]["segment_id"] for f in r.json()["features"]} == {1, 6}
    r = await client.get("/api/segments", params={"bbox": "-95.38,29.74,-95.37,29.75"})
    assert {f["properties"]["segment_id"] for f in r.json()["features"]} == {1}
