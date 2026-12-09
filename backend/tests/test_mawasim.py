"""Mawasim ingester: parsing, map links, short-link resolution and the upsert into PostGIS."""

import json
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import text

from services import mawasim

NOW = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)


def fs_doc(doc_id: str, **fields) -> dict:
    """A Firestore REST document with the given plain fields."""

    def enc(v):
        if isinstance(v, bool):
            return {"booleanValue": v}
        if isinstance(v, int):
            return {"integerValue": str(v)}
        if isinstance(v, float):
            return {"doubleValue": v}
        if isinstance(v, datetime):
            return {"timestampValue": v.isoformat().replace("+00:00", "Z")}
        return {"stringValue": v}

    return {
        "name": f"projects/mawasim-ly/databases/(default)/documents/reports/{doc_id}",
        "fields": {k: enc(v) for k, v in fields.items()},
    }


def report(doc_id="r1", **kw) -> mawasim.MawasimReport:
    base = dict(
        id=doc_id,
        reported_at=NOW - timedelta(hours=1),
        city=mawasim.MISRATA,
        level="closed",
        place="قرارة",
        note="بحر",
        map_url=None,
        lat=None,
        lng=None,
        confirms=0,
        opens=0,
        cleared=False,
    )
    base.update(kw)
    return mawasim.MawasimReport(**base)


# --------------------------------------------------------------------------- pure


def test_coords_from_links():
    assert mawasim.coords_from_link("https://www.google.com/maps?q=32.36444,15.12413") == (
        32.36444,
        15.12413,
    )
    assert mawasim.coords_from_link(
        "https://maps.google.com/?q=32.3450103,15.0230614&entry=gps&g_st=ic"
    ) == (32.3450103, 15.0230614)
    assert mawasim.coords_from_link(
        "https://www.google.com/maps/place/X/@32.37,15.09,17z/data=!3d32.3712!4d15.0931"
    ) == (32.3712, 15.0931)
    assert mawasim.coords_from_link("https://www.google.com/maps/search/32.351,+15.104") == (
        32.351,
        15.104,
    )
    # A consent page wraps the real link, URL-encoded.
    assert mawasim.coords_from_link(
        "https://consent.google.com/m?continue=https://www.google.com/maps/place/@32.36,15.11,17z"
    ) == (32.36, 15.11)
    assert mawasim.coords_from_link("https://maps.app.goo.gl/mZLpgXnJNNAXNYKQ7?g_st=ic") is None
    assert mawasim.coords_from_link(None) is None


def test_parse_run_query():
    payload = [
        {
            "document": fs_doc(
                "abc",
                t=NOW,
                city=mawasim.MISRATA,
                level="deep",
                place="جزيرة التومي",
                map="https://maps.app.goo.gl/x",
                lat=32.36,
                lng=15.12,
                confirms=2,
                opens=1,
                cleared=False,
            ),
            "readTime": "x",
        },
        {"document": fs_doc("no-time", city="x")},
        {"readTime": "only"},
    ]
    [r] = mawasim.parse_run_query(payload)
    assert r.id == "abc" and r.reported_at == NOW and r.level == "deep"
    assert r.located() == (32.36, 15.12)
    assert r.severity == 3
    assert r.confirmations == 3
    assert r.confidence == 75 + 2 * 15 - 25
    assert r.active


def test_timestamp_nanoseconds():
    assert mawasim.parse_timestamp("2026-12-09T07:59:01.123456789Z") == datetime(
        2026, 12, 9, 7, 59, 1, 123456, tzinfo=UTC
    )


def test_severity_and_votes():
    assert report(level="trapped").severity == 3
    assert report(level="caution").severity == 1
    assert report(level="drain").severity == 1
    assert report(level=None).severity == mawasim.DEFAULT_SEVERITY
    assert not report(cleared=True).active
    assert not report(opens=3).active  # 75 - 75 = 0


async def test_resolve_short_link_follows_redirects():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.host == "maps.app.goo.gl":
            return httpx.Response(302, headers={"location": "https://maps.google.com/?cid=1"})
        return httpx.Response(
            302, headers={"location": "https://www.google.com/maps/place/X/@32.35,15.02,17z"}
        )

    pos = await mawasim.resolve_link(
        "https://maps.app.goo.gl/abc?g_st=ic", httpx.MockTransport(handler)
    )
    assert pos == (32.35, 15.02)
    assert len(seen) == 2


async def test_resolve_ignores_non_google_links():
    def handler(req):  # pragma: no cover - must not be called
        raise AssertionError("fetched a non-Google link")

    assert (
        await mawasim.resolve_link("https://evil.example/x", httpx.MockTransport(handler)) is None
    )


async def test_fetch_reports_runs_the_24h_query():
    captured = {}

    def handler(req: httpx.Request) -> httpx.Response:
        captured["url"] = str(req.url)
        captured["body"] = json.loads(req.content)
        return httpx.Response(200, json=[{"document": fs_doc("a", t=NOW, city="طرابلس")}])

    reports = await mawasim.fetch_reports(NOW, httpx.MockTransport(handler))
    assert [r.id for r in reports] == ["a"]
    assert "projects/mawasim-ly/databases/(default)/documents:runQuery" in captured["url"]
    q = captured["body"]["structuredQuery"]
    assert q["from"] == [{"collectionId": "reports"}]
    assert q["where"]["fieldFilter"]["value"]["timestampValue"] == "2026-12-08T08:00:00Z"


# --------------------------------------------------------------------------- database


async def _segment_point(session) -> tuple[int, float, float]:
    row = (
        await session.execute(
            text(
                "SELECT segment_id, ST_Y(ST_LineInterpolatePoint(geom, 0.5)) AS lat, "
                "ST_X(ST_LineInterpolatePoint(geom, 0.5)) AS lng "
                "FROM road_segments ORDER BY segment_id LIMIT 1"
            )
        )
    ).one()
    return row.segment_id, row.lat, row.lng


async def _row(session, ext_id: str):
    return (
        (
            await session.execute(
                text(
                    "SELECT segment_id, severity_level, confidence_score::float AS c, is_active, "
                    "confirmations_count, denials_count, source_type, external_place, created_at "
                    "FROM flood_reports WHERE external_source = 'mawasim' AND external_id = :id"
                ),
                {"id": ext_id},
            )
        )
        .mappings()
        .one_or_none()
    )


async def test_sync_inserts_misrata_reports_on_the_nearest_road(db_session):
    seg, lat, lng = await _segment_point(db_session)
    result = await mawasim.sync_reports(
        db_session,
        [
            report("near", lat=lat, lng=lng),
            report("tripoli", city="طرابلس", lat=32.88, lng=13.19),
            report("nowhere"),
            report("far", lat=32.88, lng=13.19),  # says Misrata, but is in Tripoli
        ],
    )
    assert result.as_dict() == {
        "fetched": 4,
        "in_city": 3,
        "inserted": 1,
        "updated": 0,
        "unlocated": 1,
        "out_of_area": 1,
    }
    row = await _row(db_session, "near")
    assert row["segment_id"] == seg
    assert row["source_type"] == "external_feed"
    assert row["severity_level"] == 3 and row["is_active"] and row["c"] == 75
    assert row["external_place"] == "قرارة"
    assert row["created_at"] == NOW - timedelta(hours=1)
    assert await _row(db_session, "tripoli") is None


async def test_sync_follows_mawasim_votes(db_session):
    _, lat, lng = await _segment_point(db_session)
    await mawasim.sync_reports(db_session, [report("v", lat=lat, lng=lng)])
    # Our decay retired it; a new confirmation on Mawasim brings it back.
    await db_session.execute(
        text(
            "UPDATE flood_reports SET is_active = FALSE, confidence_score = 10 "
            "WHERE external_id = 'v'"
        )
    )
    result = await mawasim.sync_reports(db_session, [report("v", lat=lat, lng=lng, confirms=1)])
    assert result.updated == 1 and result.inserted == 0
    row = await _row(db_session, "v")
    assert row["is_active"] and row["c"] == 90 and row["confirmations_count"] == 2

    # Re-syncing the same votes changes nothing.
    await mawasim.sync_reports(db_session, [report("v", lat=lat, lng=lng, confirms=1)])
    assert (await _row(db_session, "v"))["c"] == 90

    # A "road reopened" vote lowers it; Mawasim clearing the road retires it.
    await mawasim.sync_reports(db_session, [report("v", lat=lat, lng=lng, confirms=1, opens=1)])
    row = await _row(db_session, "v")
    assert row["c"] == 65 and row["denials_count"] == 1 and row["is_active"]
    await mawasim.sync_reports(
        db_session, [report("v", lat=lat, lng=lng, confirms=1, opens=2, cleared=True)]
    )
    assert not (await _row(db_session, "v"))["is_active"]


async def test_sync_resolves_short_links_once(db_session):
    _, lat, lng = await _segment_point(db_session)
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url))
        return httpx.Response(
            302, headers={"location": f"https://www.google.com/maps?q={lat},{lng}"}
        )

    transport = httpx.MockTransport(handler)
    short = report("s", map_url="https://maps.app.goo.gl/abc?g_st=ic", level="caution")
    assert (await mawasim.sync_reports(db_session, [short], transport)).inserted == 1
    assert (await mawasim.sync_reports(db_session, [short], transport)).updated == 1
    assert len(calls) == 1  # known reports are never resolved again
    assert (await _row(db_session, "s"))["severity_level"] == 1


async def test_external_reports_show_on_the_hazard_feed(client, db_session):
    _, lat, lng = await _segment_point(db_session)
    await mawasim.sync_reports(
        db_session, [report("feed", lat=lat, lng=lng, map_url="https://maps.app.goo.gl/q")]
    )
    res = await client.get("/api/hazards/active")
    assert res.status_code == 200
    props = [
        f["properties"]
        for f in res.json()["features"]
        if f["properties"].get("source_type") == "external_feed"
    ]
    assert props and props[0]["external_place"] == "قرارة"


# --------------------------------------------------------------------------- backfill


async def test_fetch_window_pages_back_in_time():
    bodies = []
    first = [
        {"document": fs_doc(f"p{i}", t=NOW - timedelta(days=2, minutes=i), city="x")}
        for i in range(mawasim.FEED_LIMIT)
    ]
    second = [{"document": fs_doc("last", t=NOW - timedelta(days=5), city="x")}]

    def handler(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json=first if len(bodies) == 1 else second)

    out = await mawasim.fetch_window(
        NOW - timedelta(days=30), NOW - timedelta(days=1), httpx.MockTransport(handler), 5
    )
    assert len(out) == mawasim.FEED_LIMIT + 1 and len(bodies) == 2
    f1 = bodies[0]["structuredQuery"]["where"]["compositeFilter"]["filters"]
    assert f1[1]["fieldFilter"]["value"]["timestampValue"] == "2026-12-08T08:00:00Z"
    # The second page starts below the oldest report of the first.
    f2 = bodies[1]["structuredQuery"]["where"]["compositeFilter"]["filters"]
    assert f2[1]["fieldFilter"]["value"]["timestampValue"] == "2026-12-07T03:01:00Z"


async def test_backfill_loads_past_reports_retired(db_session):
    _, lat, lng = await _segment_point(db_session)
    old = NOW - timedelta(days=3)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "document": fs_doc(
                        "old", t=old, city=mawasim.MISRATA, level="deep", lat=lat, lng=lng
                    )
                }
            ],
        )

    transport = httpx.MockTransport(handler)
    result = await mawasim.run_backfill(db_session, 60, NOW, transport)
    assert result.inserted == 1
    row = await _row(db_session, "old")
    assert not row["is_active"] and row["created_at"] == old and row["severity_level"] == 3
    # Running it again leaves the stored report alone.
    again = await mawasim.run_backfill(db_session, 60, NOW, transport)
    assert again.inserted == 0 and again.updated == 0


async def test_backfill_within_live_window_does_nothing():
    def handler(req):  # pragma: no cover - must not be called
        raise AssertionError("fetched")

    result = await mawasim.run_backfill(None, 1, NOW, httpx.MockTransport(handler))
    assert result.fetched == 0
