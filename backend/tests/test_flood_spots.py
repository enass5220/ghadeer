"""Flood spots stay on the map until someone confirms the water gone, then stay known.

Misrata's floodwater rarely drains, so time only dims a spot (to 20%); drivers' "cleared"
votes, an operator, or Mawasim's "road reopened" retire it. A retired spot counts into its
road's known_flood_count (migration 010's trigger), so the road is flagged in future storms.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text

from services import mawasim
from services.scheduler import STILL_THERE_FLOOR, run_confidence_decay
from tests.conftest import ADMIN_HEADERS, set_weather
from tests.test_mawasim import report

TRIPOLI_ST = 4  # seed road with no known floods and a low basin score


async def _known(session, segment_id: int = TRIPOLI_ST) -> int:
    return (
        await session.execute(
            text("SELECT known_flood_count FROM road_segments WHERE segment_id = :id"),
            {"id": segment_id},
        )
    ).scalar_one()


async def _spot(session, hours_ago: float = 3, segment_id: int = TRIPOLI_ST, **cols) -> str:
    """A driver's flood report on the road, filed `hours_ago`."""
    values = {"source_type": "crowd_report", "confirmations_count": 1, **cols}
    names = ", ".join(values)
    params = ", ".join(f":{k}" for k in values)
    return str(
        (
            await session.execute(
                text(
                    f"""
                    INSERT INTO flood_reports (segment_id, geom, severity_level,
                        confidence_score, created_at, last_confirmed_at,
                        confidence_updated_at, {names})
                    SELECT segment_id, ST_LineInterpolatePoint(geom, 0.5), 2, 75,
                           NOW() - make_interval(hours => :h),
                           NOW() - make_interval(hours => :h),
                           NOW() - make_interval(hours => :h), {params}
                    FROM road_segments WHERE segment_id = :seg
                    RETURNING report_id
                    """
                ),
                {"h": hours_ago, "seg": segment_id, **values},
            )
        ).scalar_one()
    )


async def _state(session, rid: str):
    return (
        (
            await session.execute(
                text(
                    "SELECT is_active, retired_at, known_spot_counted, "
                    "confidence_score::float AS c FROM flood_reports WHERE report_id = :id"
                ),
                {"id": rid},
            )
        )
        .mappings()
        .one()
    )


async def test_an_unchecked_spot_stays_on_the_drivers_map_for_weeks(client, db_session):
    rid = await _spot(db_session, hours_ago=24 * 21)
    await run_confidence_decay(db_session, is_raining=False)
    st = await _state(db_session, rid)
    assert st["is_active"] and st["c"] == STILL_THERE_FLOOR and st["retired_at"] is None

    hazards = (await client.get("/api/hazards/active")).json()["features"]
    mine = [f["properties"] for f in hazards if f["properties"].get("report_id") == rid]
    assert mine and mine[0]["confidence_score"] == STILL_THERE_FLOOR
    assert mine[0]["last_seen_at"] is not None

    # ...and the operator is asked to check it.
    o = (await client.get("/api/admin/overview", headers=ADMIN_HEADERS)).json()
    rechecks = {
        f["properties"]["segment_id"]: f["properties"] for f in o["recheck_segments"]["features"]
    }
    assert rechecks[TRIPOLI_ST]["still_there"] == STILL_THERE_FLOOR


async def test_drivers_clearing_a_spot_retires_it_and_remembers_the_road(client, db_session):
    rid = await _spot(db_session, hours_ago=5)
    before = await _known(db_session)
    for _ in range(3):  # 75 -> 50 -> 25 -> 0
        r = await client.post(f"/api/reports/{rid}/verify", json={"action": "deny"})
        assert r.status_code == 200
    st = await _state(db_session, rid)
    assert not st["is_active"] and st["retired_at"] is not None and st["known_spot_counted"]
    assert await _known(db_session) == before + 1

    # In the next storm the road is flagged to drivers as a known flood spot.
    await set_weather(db_session, 4.0)
    hazards = (await client.get("/api/hazards/active")).json()["features"]
    seg = [
        f["properties"]
        for f in hazards
        if f["properties"]["hazard_type"] == "segment_risk"
        and f["properties"]["segment_id"] == TRIPOLI_ST
    ]
    assert seg and seg[0]["risk_reason"] == "known_flood"


async def test_a_false_alarm_cleared_at_once_is_not_remembered(client, db_session):
    before = await _known(db_session)
    rid = await _spot(db_session, hours_ago=0.2)
    for _ in range(3):
        await client.post(f"/api/reports/{rid}/verify", json={"action": "deny"})
    st = await _state(db_session, rid)
    assert not st["is_active"] and not st["known_spot_counted"]
    assert await _known(db_session) == before


async def test_operator_archive_counts_once_even_if_the_spot_comes_back(client, db_session):
    rid = await _spot(db_session, hours_ago=8)
    before = await _known(db_session)
    r = await client.post(f"/api/admin/reports/{rid}/close", headers=ADMIN_HEADERS)
    assert r.status_code == 200 and not r.json()["is_active"]
    assert await _known(db_session) == before + 1

    # Back on the map (e.g. a new confirmation), then retired again: still counted once.
    await db_session.execute(
        text("UPDATE flood_reports SET is_active = TRUE WHERE report_id = :id"), {"id": rid}
    )
    assert (await _state(db_session, rid))["retired_at"] is None
    await client.post(f"/api/admin/reports/{rid}/close", headers=ADMIN_HEADERS)
    assert await _known(db_session) == before + 1


async def test_operator_confirmed_water_is_counted_by_the_field_check_only(client, db_session):
    before = await _known(db_session)
    await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": TRIPOLI_ST, "actual_verified_state": True},
    )
    assert await _known(db_session) == before + 1
    await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": TRIPOLI_ST, "actual_verified_state": False},
    )
    assert await _known(db_session) == before + 1


async def test_operator_finding_a_fresh_report_dry_is_a_false_alarm(client, db_session):
    rid = await _spot(db_session, hours_ago=2)
    before = await _known(db_session)
    await client.post(
        "/api/admin/field-verify",
        headers=ADMIN_HEADERS,
        json={"segment_id": TRIPOLI_ST, "report_id": rid, "actual_verified_state": False},
    )
    st = await _state(db_session, rid)
    assert not st["is_active"] and not st["known_spot_counted"]
    assert await _known(db_session) == before


async def test_unconfirmed_traffic_anomaly_expires_without_becoming_a_known_spot(db_session):
    rid = await _spot(
        db_session, hours_ago=10, source_type="traffic_anomaly", confirmations_count=0
    )
    before = await _known(db_session)
    await run_confidence_decay(db_session, is_raining=False)
    st = await _state(db_session, rid)
    assert not st["is_active"] and not st["known_spot_counted"]
    assert await _known(db_session) == before


async def _road_point(session, segment_id: int = TRIPOLI_ST) -> tuple[float, float]:
    row = (
        await session.execute(
            text(
                "SELECT ST_Y(ST_LineInterpolatePoint(geom, 0.5)) AS lat, "
                "ST_X(ST_LineInterpolatePoint(geom, 0.5)) AS lng "
                "FROM road_segments WHERE segment_id = :id"
            ),
            {"id": segment_id},
        )
    ).one()
    return row.lat, row.lng


async def test_mawasim_road_reopened_retires_and_remembers(db_session):
    lat, lng = await _road_point(db_session)
    before = await _known(db_session)
    old = datetime.now(UTC) - timedelta(hours=6)
    await mawasim.sync_reports(db_session, [report("gone", lat=lat, lng=lng, reported_at=old)])
    await mawasim.sync_reports(
        db_session,
        [report("gone", lat=lat, lng=lng, reported_at=old, opens=1, cleared=True)],
    )
    assert await _known(db_session) == before + 1


async def test_mawasim_backfill_reports_are_known_spots(db_session):
    lat, lng = await _road_point(db_session)
    before = await _known(db_session)
    old = datetime.now(UTC) - timedelta(days=20)
    await mawasim.sync_reports(
        db_session, [report("past", lat=lat, lng=lng, reported_at=old)], historical=True
    )
    assert await _known(db_session) == before + 1
