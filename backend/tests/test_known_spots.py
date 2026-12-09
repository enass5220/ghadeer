"""Known flood spots (migration 011): every place a person reported or an operator confirmed
flooded is kept for good. Clearing a report only takes it off the live map; human reports are
never retired by time; the spot stays as a reference marker and for ML training."""

from sqlalchemy import text

from services import mawasim
from services.scheduler import run_confidence_decay
from tests.conftest import ADMIN_HEADERS
from tests.test_mawasim import report as mawasim_report

RING_ROAD = 5  # seed road with no reports, no field checks and no known spot
RING_MID = (15.085, 32.364)  # on segment 5


async def _spots(session, segment_id: int = RING_ROAD) -> list[dict]:
    return [
        dict(r)
        for r in (
            await session.execute(
                text(
                    "SELECT spot_id, max_severity, times_reported, times_confirmed_flooded, "
                    "last_reported_at, last_confirmed_flooded_at, last_flooded_at, "
                    "last_report_id, notes FROM known_flood_spots WHERE segment_id = :s"
                ),
                {"s": segment_id},
            )
        ).mappings()
    ]


async def _report(client, severity: int = 2, lng: float = RING_MID[0], lat: float = RING_MID[1]):
    r = await client.post("/api/reports", json={"lat": lat, "lng": lng, "severity_level": severity})
    assert r.status_code == 201, r.text
    return r.json()


async def test_a_drivers_report_creates_a_known_spot(client, db_session):
    assert await _spots(db_session) == []
    body = await _report(client, severity=2)
    assert body["segment_id"] == RING_ROAD
    [spot] = await _spots(db_session)
    assert spot["times_reported"] == 1 and spot["times_confirmed_flooded"] == 0
    assert spot["max_severity"] == 2
    assert str(spot["last_report_id"]) == body["report_id"]
    linked = (
        await db_session.execute(
            text("SELECT known_spot_id FROM flood_reports WHERE report_id = :id"),
            {"id": body["report_id"]},
        )
    ).scalar_one()
    assert linked == spot["spot_id"]


async def test_a_second_report_nearby_updates_the_same_spot(client, db_session):
    await _report(client, severity=1)
    await _report(client, severity=3, lng=RING_MID[0] + 0.0003)  # ~30 m away, same road
    [spot] = await _spots(db_session)
    assert spot["times_reported"] == 2 and spot["max_severity"] == 3


async def test_a_report_off_any_road_still_becomes_a_spot(client, db_session):
    body = await _report(client, lng=15.2000, lat=32.3000)  # open ground, no road in reach
    assert body["segment_id"] is None
    n = (
        await db_session.execute(
            text(
                "SELECT times_reported FROM known_flood_spots "
                "WHERE ST_DWithin(geom::geography, "
                "ST_SetSRID(ST_MakePoint(15.2, 32.3), 4326)::geography, 5)"
            )
        )
    ).scalar_one()
    assert n == 1


async def test_clearing_a_report_keeps_its_spot(client, db_session):
    body = await _report(client)
    for _ in range(3):  # 75 -> 50 -> 25 -> 0: drivers say the water is gone
        await client.post(f"/api/reports/{body['report_id']}/verify", json={"action": "deny"})
    active = (
        await db_session.execute(
            text("SELECT is_active FROM flood_reports WHERE report_id = :id"),
            {"id": body["report_id"]},
        )
    ).scalar_one()
    assert active is False
    [spot] = await _spots(db_session)
    assert spot["times_reported"] == 1

    feed = (await client.get("/api/hazards/known-spots")).json()["features"]
    mine = [f["properties"] for f in feed if f["properties"]["spot_id"] == str(spot["spot_id"])]
    assert mine and mine[0]["active_now"] is False
    assert "notes" not in mine[0]  # free text stays in the admin feed


async def test_human_reports_are_never_retired_by_decay(client, db_session):
    body = await _report(client)
    # A month old and voted down to 10%: still a person's report, so it stays on the map.
    await db_session.execute(
        text(
            "UPDATE flood_reports SET confidence_score = 10, "
            "confidence_updated_at = NOW() - interval '30 days', "
            "last_confirmed_at = NOW() - interval '30 days' WHERE report_id = :id"
        ),
        {"id": body["report_id"]},
    )
    await run_confidence_decay(db_session, is_raining=False)
    active = (
        await db_session.execute(
            text("SELECT is_active FROM flood_reports WHERE report_id = :id"),
            {"id": body["report_id"]},
        )
    ).scalar_one()
    assert active is True


async def test_unconfirmed_machine_signals_still_retire(db_session):
    rid = (
        await db_session.execute(
            text(
                "INSERT INTO flood_reports (segment_id, geom, severity_level, confidence_score, "
                "source_type, confirmations_count, created_at, last_confirmed_at, "
                "confidence_updated_at) SELECT segment_id, ST_LineInterpolatePoint(geom, 0.5), "
                "2, 55, 'traffic_anomaly', 0, NOW() - interval '10 hours', "
                "NOW() - interval '10 hours', NOW() - interval '10 hours' "
                "FROM road_segments WHERE segment_id = :s RETURNING report_id"
            ),
            {"s": RING_ROAD},
        )
    ).scalar_one()
    await run_confidence_decay(db_session, is_raining=False)
    active = (
        await db_session.execute(
            text("SELECT is_active FROM flood_reports WHERE report_id = :id"), {"id": rid}
        )
    ).scalar_one()
    assert active is False
    assert await _spots(db_session) == []  # nobody saw water: no known spot


async def test_field_check_flooded_records_a_confirmed_spot(client, db_session):
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={
            "segment_id": RING_ROAD,
            "actual_verified_state": True,
            "severity_level": 3,
            "admin_notes": "Water across both lanes",
        },
    )
    assert r.status_code == 201, r.text
    [spot] = await _spots(db_session)
    assert str(spot["spot_id"]) == r.json()["known_spot_id"]
    assert spot["times_confirmed_flooded"] == 1 and spot["times_reported"] == 0
    assert spot["max_severity"] == 3 and spot["last_confirmed_flooded_at"] is not None
    assert spot["notes"] == "Water across both lanes"

    # A driver reports the same place later: one spot, both counts.
    await _report(client, severity=1)
    [spot] = await _spots(db_session)
    assert spot["times_reported"] == 1 and spot["times_confirmed_flooded"] == 1
    assert spot["max_severity"] == 3

    admin = (await client.get("/api/admin/known-spots", headers=ADMIN_HEADERS)).json()
    mine = [f["properties"] for f in admin["features"] if f["properties"]["segment_id"] == 5]
    assert mine[0]["notes"] == "Water across both lanes" and mine[0]["active_now"] is True
    overview = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    assert any(f["properties"]["segment_id"] == 5 for f in overview["known_spots"]["features"])


async def test_field_check_clear_records_nothing(client, db_session):
    r = await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": RING_ROAD, "actual_verified_state": False},
    )
    assert r.status_code == 201 and r.json()["known_spot_id"] is None
    assert await _spots(db_session) == []


async def test_mawasim_reports_feed_known_spots_but_drain_complaints_do_not(db_session):
    lng, lat = RING_MID
    await mawasim.sync_reports(
        db_session,
        [
            mawasim_report("water", lat=lat, lng=lng, level="deep"),
            mawasim_report("drain", lat=32.3640, lng=15.0890, level="drain"),
        ],
    )
    [spot] = await _spots(db_session)
    assert spot["times_reported"] == 1 and spot["max_severity"] == 3
    assert spot["notes"] == "قرارة"  # Mawasim's place name

    # The next sync updates the same Mawasim row: not a new report.
    await mawasim.sync_reports(db_session, [mawasim_report("water", lat=lat, lng=lng)])
    [spot] = await _spots(db_session)
    assert spot["times_reported"] == 1


async def test_every_stored_human_report_has_a_spot(db_session):
    """Seeded reports went in through the trigger; older ones through the migration backfill."""
    missing = (
        await db_session.execute(
            text(
                "SELECT COUNT(*) FROM flood_reports "
                "WHERE source_type = 'crowd_report' AND known_spot_id IS NULL"
            )
        )
    ).scalar_one()
    assert missing == 0
