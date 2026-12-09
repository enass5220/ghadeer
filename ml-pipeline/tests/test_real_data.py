"""Real Misrata data: weather backfill, crowd reports, hard negatives, weights, similarity."""

import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import numpy as np
import pandas as pd
import pytest

from floodml import weather_history as wh
from floodml.data import RealTables, sqlalchemy_sync_url
from floodml.dataset import assemble, hard_negatives
from floodml.export import export_model, load_model
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN, build_features
from floodml.predict import flood_probability, predict_proba
from floodml.similarity import fit_terrain_profile, terrain_similarity
from train_model import XGB_PARAMS, train

STORM = datetime(2026, 12, 7, 14, 20, tzinfo=UTC)
NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


# --------------------------------------------------------------------------- weather


def hourly_body(start: datetime, hours: int, rain: dict[datetime, float], soil_key: str):
    times = [start + timedelta(hours=h) for h in range(hours)]
    return {
        "hourly": {
            "time": [t.strftime("%Y-%m-%dT%H:%M") for t in times],
            "precipitation": [rain.get(t, 0.0) for t in times],
            soil_key: [0.31] * hours,
        }
    }


def test_event_hour_is_the_hour_containing_the_event():
    assert wh.event_hour(STORM) == datetime(2026, 12, 7, 15, tzinfo=UTC)
    on_the_hour = datetime(2026, 12, 7, 15, tzinfo=UTC)
    assert wh.event_hour(on_the_hour) == on_the_hour
    assert wh.event_hour(datetime(2026, 12, 7, 14, 20)) == on_the_hour  # naive = UTC


def test_totals_at_sums_1h_3h_24h():
    h15 = datetime(2026, 12, 7, 15, tzinfo=UTC)
    hourly = {h15 - timedelta(hours=k): (1.0, 0.3) for k in range(30)}
    hourly[h15 - timedelta(hours=50)] = (20.0, 0.3)  # a storm two days earlier
    hourly[h15] = (6.0, 0.35)
    hourly[h15 - timedelta(hours=2)] = (4.0, 0.3)
    w = wh.totals_at(hourly, h15)
    assert (w.precipitation_1h_mm, w.precipitation_3h_mm, w.precipitation_24h_mm) == (
        6.0,
        11.0,
        6.0 + 4.0 + 22 * 1.0,
    )
    assert w.soil_moisture_m3m3 == 0.35
    assert w.precipitation_72h_mm == 6.0 + 4.0 + 28 * 1.0 + 20.0  # missing hours count as dry
    assert wh.totals_at(hourly, h15 + timedelta(hours=1)) is None  # hour not served yet


def test_backfill_groups_requests_and_routes_old_events_to_archive():
    calls = []
    h15 = wh.event_hour(STORM)
    old = datetime(2026, 1, 10, 8, 0, tzinfo=UTC)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        q = request.url.params
        archive = "archive" in str(request.url)
        soil = wh.ARCHIVE_SOIL if archive else wh.FORECAST_SOIL
        assert q["hourly"] == f"precipitation,{soil}" and q["timezone"] == "UTC"
        start = datetime.fromisoformat(q["start_date"]).replace(tzinfo=UTC)
        return httpx.Response(200, json=hourly_body(start, 120, {h15: 12.5, old: 3.0}, soil))

    client = httpx.Client(transport=httpx.MockTransport(handler))
    got = wh.backfill(
        [
            (STORM, 32.371, 15.092),
            (STORM + timedelta(minutes=10), 32.374, 15.101),
            (old, 32.37, 15.09),
        ],
        client=client,
        now=NOW,
    )
    assert len(calls) == 2  # two reports of the same storm and cell share one request
    assert sorted("archive" in str(c.url) for c in calls) == [False, True]
    assert got[0].precipitation_1h_mm == 12.5 and got[1].precipitation_1h_mm == 12.5
    assert got[0].soil_moisture_m3m3 == 0.31
    assert got[2].precipitation_1h_mm == 3.0


def test_backfill_failure_gives_none_not_an_exception():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert wh.backfill([(STORM, 32.37, 15.09)], client=client, now=NOW) == [None]


def test_apply_backfill_keeps_operator_logged_rain():
    df = pd.DataFrame(
        {
            "event_at": [STORM, STORM],
            "latitude": [32.37, 32.37],
            "longitude": [15.09, 15.09],
            "precipitation_1h_mm": [9.0, np.nan],
            "precipitation_24h_mm": [20.0, 1.0],
        }
    )
    fake = wh.EventWeather(5.0, 8.0, 30.0, 0.4)
    out = wh.apply_backfill(
        df, prefer_existing=("precipitation_1h_mm",), fetch=lambda ev: [fake] * len(ev)
    )
    assert out["precipitation_1h_mm"].tolist() == [9.0, 5.0]  # logged value kept
    assert out["precipitation_24h_mm"].tolist() == [30.0, 30.0]  # not preferred: replaced
    assert out["precipitation_3h_mm"].tolist() == [8.0, 8.0]
    assert out["weather_backfilled"].all()


# --------------------------------------------------------------------------- real rows


def misrata_tables(n_reports: int = 3, n_segments: int = 40, seed: int = 0) -> RealTables:
    """Reported roads are deep dips; the rest of the network is mostly flat."""
    rng = np.random.default_rng(seed)
    seg = pd.DataFrame(
        {
            "segment_id": np.arange(1, n_segments + 1),
            "basin_risk_score": rng.uniform(0, 25, n_segments),
            "min_elevation": rng.uniform(5, 40, n_segments),
            "length_m": rng.uniform(80, 250, n_segments),
            "negative_candidate": True,
        }
    )
    seg["max_elevation"] = seg["min_elevation"] + rng.uniform(0, 1.5, n_segments)
    dips = seg.index[:n_reports]
    seg.loc[dips, ["basin_risk_score", "min_elevation"]] = [[60.0, 6.0]] * n_reports
    seg.loc[dips, "max_elevation"] = 10.0
    seg.loc[dips, "negative_candidate"] = False
    rep = seg.loc[
        dips, ["segment_id", "basin_risk_score", "min_elevation", "max_elevation", "length_m"]
    ].copy()
    rep["report_id"] = [f"r{i}" for i in range(n_reports)]
    rep["event_at"] = [STORM + timedelta(minutes=5 * i) for i in range(n_reports)]
    rep["latitude"], rep["longitude"] = 32.37, 15.09
    rep["confidence_score"] = 0.07  # decayed and retired, as in the live database
    rep["is_active"] = False
    rep["soil_moisture_m3m3"] = np.nan
    ver = pd.DataFrame(
        columns=[
            "verification_id",
            "segment_id",
            "event_at",
            "latitude",
            "longitude",
            "actual_verified_state",
            "precipitation_1h_mm",
            "precipitation_24h_mm",
            "basin_risk_score",
            "min_elevation",
            "max_elevation",
            "length_m",
            "soil_moisture_m3m3",
        ]
    )
    return RealTables(ver, rep.reset_index(drop=True), seg)


def storm_weather(events):
    return [wh.EventWeather(14.0, 26.0, 41.0, 0.38) for _ in events]


def test_reports_become_weighted_positives_with_4x_hard_negatives():
    df = assemble(None, False, tables=misrata_tables(3), fetch_weather=storm_weather)
    src = df["source"].value_counts().to_dict()
    assert src == {"crowd_report": 3, "hard_negative": 12}
    assert df.loc[df.source == "crowd_report", LABEL_COLUMN].all()
    assert not df.loc[df.source == "hard_negative", LABEL_COLUMN].any()
    assert (df["sample_weight"] == 5.0).all()
    # Negatives share the storm's weather, are unflooded roads, and never repeat in one hour.
    neg = df[df.source == "hard_negative"]
    assert (neg["precipitation_3h_mm"] == 26.0).all() and (neg["soil_moisture_m3m3"] == 0.38).all()
    assert not set(neg.segment_id) & {1, 2, 3}
    assert neg.segment_id.is_unique


def test_synthetic_rows_weigh_one():
    df = assemble(None, True, 200, tables=misrata_tables(2), fetch_weather=storm_weather)
    assert set(df.loc[df.source == "synthetic", "sample_weight"]) == {1.0}
    assert set(df.loc[df.source != "synthetic", "sample_weight"]) == {5.0}
    assert not df[FEATURE_COLUMNS].isna().any().any()


def test_stored_weather_is_the_fallback_when_open_meteo_fails():
    t = misrata_tables(1)
    t.reports["stored_precipitation_1h_mm"] = 2.5
    t.reports["stored_precipitation_24h_mm"] = 7.0
    df = assemble(None, False, tables=t, fetch_weather=lambda ev: [None] * len(ev))
    rep = df[df.source == "crowd_report"].iloc[0]
    assert rep["precipitation_1h_mm"] == 2.5 and rep["precipitation_24h_mm"] == 7.0


def test_floods_with_unknown_rain_are_skipped():
    df = assemble(
        None, True, 100, tables=misrata_tables(2), fetch_weather=lambda ev: [None] * len(ev)
    )
    assert set(df.source) == {"synthetic"}


def test_hard_negatives_cap_at_the_pool_size():
    t = misrata_tables(3, n_segments=8)
    real = t.reports.assign(**{LABEL_COLUMN: True, "precipitation_1h_mm": 1.0})
    neg = hard_negatives(real, t.segments, 4)
    assert len(neg) == 5  # 8 segments minus the 3 reported ones


# --------------------------------------------------------------------------- training


def test_regularisation_settings():
    assert XGB_PARAMS["max_depth"] == 3 and XGB_PARAMS["min_child_weight"] == 2
    assert XGB_PARAMS["reg_lambda"] == 2.0 and XGB_PARAMS["subsample"] == 0.8


def test_training_on_reports_flags_terrain_twins_in_rain(tmp_path):
    df = assemble(None, True, 3000, tables=misrata_tables(4), fetch_weather=storm_weather)
    model, meta = train(df)
    assert meta["crowd_report_samples_count"] == 4 and meta["hard_negative_samples_count"] == 16
    assert meta["real_positive_count"] == 4
    prof = meta["terrain_similarity"]
    assert prof["prototype_count"] == 4  # one per reported road
    assert prof["storm_precipitation_3h_mm"] == 26.0
    assert meta["hard_negatives_terrain_twins"] == 0  # flat roads do not look like the dips

    path = export_model(model, tmp_path, meta)
    loaded, meta2 = load_model(path)
    json.dumps(meta2)  # metadata stays plain JSON
    twin = {
        "basin_risk_score": 59.0,
        "min_elevation": 6.3,
        "max_elevation": 10.1,
        "length_m": 160.0,
        "soil_moisture_m3m3": 0.3,
    }
    flat = {
        "basin_risk_score": 8.0,
        "min_elevation": 30.0,
        "max_elevation": 30.5,
        "length_m": 160.0,
        "soil_moisture_m3m3": 0.3,
    }
    storm = {"precipitation_1h_mm": 14.0, "precipitation_3h_mm": 26.0, "precipitation_24h_mm": 41.0}
    dry = {"precipitation_1h_mm": 0.0, "precipitation_3h_mm": 0.0, "precipitation_24h_mm": 0.0}
    X = build_features(
        [
            {**twin, **storm},
            {**flat, **storm},
            {**twin, **dry},
            {**twin, **storm, "precipitation_1h_mm": 3.0, "precipitation_3h_mm": 6.5},
        ]
    )
    p, sim = flood_probability(loaded, meta2, X)
    assert sim[0] > 0.9 and sim[1] < 0.05
    assert p[0] >= 0.70  # the twin road is a hazard in the same storm
    assert p[1] < 0.70  # a flat road is not
    assert p[2] == pytest.approx(predict_proba(loaded, meta2, X)[2])  # dry: model only
    assert p[3] < p[0]  # a quarter of the storm's rain lifts it less


def test_no_real_floods_means_no_similarity():
    df = assemble(None, True, 500)
    assert fit_terrain_profile(df) is None
    _, meta = train(df)
    assert meta["terrain_similarity"] is None
    X = build_features([{"precipitation_1h_mm": 5}])
    assert terrain_similarity(None, X).tolist() == [0.0]


# --------------------------------------------------------------------------- PostGIS

DB_URL = os.environ.get("TEST_DATABASE_URL")


@pytest.mark.skipif(not DB_URL, reason="set TEST_DATABASE_URL to a migrated PostGIS database")
def test_report_and_segment_queries_against_postgis():
    from sqlalchemy import create_engine, text

    from floodml.data import query_real_tables

    engine = create_engine(sqlalchemy_sync_url(DB_URL))
    conn = engine.connect()
    trans = conn.begin()
    try:
        conn.execute(
            text(
                "DELETE FROM ai_field_verifications; DELETE FROM flood_reports; "
                "DELETE FROM road_segments"
            )
        )

        def seg(i: int, lon: float) -> int:
            return conn.execute(
                text(
                    "INSERT INTO road_segments (road_name, geom, min_elevation, max_elevation, "
                    "basin_risk_score) VALUES (:n, ST_GeomFromText(:wkt, 4326), 5, 8, 40) "
                    "RETURNING segment_id"
                ),
                {"n": f"s{i}", "wkt": f"LINESTRING({lon} 32.37, {lon + 0.001} 32.37)"},
            ).scalar_one()

        ids = [seg(i, 15.0 + i * 0.01) for i in range(5)]

        def report(lon, segment_id, source="crowd_report", conf=0.07, confirms=1, denials=0):
            return conn.execute(
                text(
                    "INSERT INTO flood_reports (segment_id, geom, severity_level, "
                    "confidence_score, source_type, confirmations_count, denials_count, "
                    "is_active, created_at) VALUES (:s, ST_SetSRID(ST_MakePoint(:lon, "
                    "32.3702), 4326), 2, :c, :src, :cf, :dn, FALSE, :t) RETURNING report_id"
                ),
                {
                    "s": segment_id,
                    "lon": lon,
                    "c": conf,
                    "src": source,
                    "cf": confirms,
                    "dn": denials,
                    "t": STORM,
                },
            ).scalar_one()

        kept = report(15.0005, ids[0])  # retired by decay, never denied: used
        snapped = report(15.0105, None)  # unlinked, 20 m from segment 2: snapped and used
        report(15.0205, ids[2], denials=1)  # 75 - 25 = 50 < 60: not used
        report(15.0215, ids[2], confirms=2, denials=1)  # 75 + 15 - 25 = 65: used
        refuted = report(15.0305, ids[3])
        conn.execute(
            text(
                "INSERT INTO ai_field_verifications (segment_id, report_id, "
                "actual_verified_state, verified_at) VALUES (:s, :r, FALSE, :t)"
            ),
            {"s": ids[3], "r": refuted, "t": STORM + timedelta(hours=1)},
        )
        report(15.0405, ids[4], source="ai_prediction")  # model output: neither kind

        def driver_says_dry(segment_id, hours_after_storm):
            return conn.execute(
                text(
                    "INSERT INTO driver_ai_feedback (segment_id, action, created_at) "
                    "VALUES (:s, 'dry', :t) RETURNING feedback_id::text"
                ),
                {"s": segment_id, "t": STORM + timedelta(hours=hours_after_storm)},
            ).scalar_one()

        agreed = {driver_says_dry(ids[4], 1), driver_says_dry(ids[4], 3)}  # two agree: used
        driver_says_dry(ids[1], 1)  # alone: not used
        driver_says_dry(ids[0], 1)  # two, but a crowd report saw water there: not used
        driver_says_dry(ids[0], 2)

        t = query_real_tables(conn)
        assert set(t.reports["report_id"]) >= {str(kept), str(snapped)}
        assert len(t.reports) == 3
        assert str(refuted) not in set(t.reports["report_id"])
        snapped_row = t.reports[t.reports.report_id == str(snapped)].iloc[0]
        assert snapped_row["segment_id"] == ids[1]
        assert t.reports["evidence_confidence"].min() >= 60
        cand = dict(zip(t.segments.segment_id, t.segments.negative_candidate, strict=True))
        assert cand == {ids[0]: False, ids[1]: False, ids[2]: False, ids[3]: False, ids[4]: True}
        assert len(t.verifications) == 3 and not t.verifications.actual_verified_state.any()
        assert agreed <= set(t.verifications.verification_id)
    finally:
        trans.rollback()
        conn.close()
        engine.dispose()
