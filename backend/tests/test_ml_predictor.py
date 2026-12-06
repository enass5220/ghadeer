"""Flood model inference and the retrain endpoint, using a synthetic-bootstrap model."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import xgboost as xgb
from floodml.dataset import assemble
from floodml.export import export_model
from floodml.features import FEATURE_COLUMNS, LABEL_COLUMN
from sqlalchemy import text

from app.config import get_settings
from services import ml_predictor, weather
from services.scheduler import run_weather_poll
from tests.conftest import ADMIN_HEADERS, set_weather


@pytest.fixture
def model_dir(tmp_path, monkeypatch):
    """Point the backend at an empty model directory with a fresh predictor."""
    monkeypatch.setattr(get_settings(), "model_path", tmp_path / "flood_xgb_latest.json")
    monkeypatch.setattr(ml_predictor, "_predictor", None)
    yield tmp_path
    ml_predictor._predictor = None


@pytest.fixture
def trained_model(model_dir) -> Path:
    df = assemble(None, bootstrap_synthetic=True, synthetic_rows=3000)
    pos = df[LABEL_COLUMN].mean()
    spw = (1 - pos) / pos
    model = xgb.XGBClassifier(n_estimators=150, max_depth=4, scale_pos_weight=spw)
    model.fit(df[FEATURE_COLUMNS], df[LABEL_COLUMN].astype(int))
    meta = {
        "trained_at": datetime.now(UTC).isoformat(),
        "training_samples_count": len(df),
        "scale_pos_weight": spw,
    }
    return export_model(model, model_dir, {**meta, "f1_score": None})


async def _probs(session) -> dict[int, float]:
    rows = await session.execute(
        text("SELECT segment_id, ai_flood_probability::float FROM road_segments")
    )
    return dict(rows.all())


async def test_no_model_means_no_scoring(model_dir, db_session):
    p = ml_predictor.get_predictor()
    assert not p.loaded and "No model" in p.error
    before = await _probs(db_session)
    rain = ml_predictor.RainInputs(40, 120, 0.45)
    assert await ml_predictor.score_segments(db_session, rain) == 0
    assert await _probs(db_session) == before


async def test_scores_all_segments_by_terrain_and_rain(trained_model, db_session):
    assert ml_predictor.get_predictor().loaded
    n = await ml_predictor.score_segments(db_session, ml_predictor.RainInputs(45, 140, 0.45))
    assert n == 6
    storm = await _probs(db_session)
    # Underpass basin (1) floods before the raised ring-road section (5).
    assert storm[1] > 0.7 and storm[5] < storm[1]
    await ml_predictor.score_segments(db_session, ml_predictor.RainInputs(0.4, 1.0, 0.12))
    drizzle = await _probs(db_session)
    assert drizzle[1] < storm[1]
    assert all(0 <= p < 1 for p in drizzle.values())


async def test_rainy_weather_poll_rescores_segments(trained_model, db_session):
    await db_session.execute(text("UPDATE road_segments SET ai_flood_probability = 0"))
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    times = [(now + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(-30, 3)]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "current": {"precipitation": 38.0, "rain": 38.0, "soil_moisture_0_to_1cm": 0.46},
                "hourly": {"time": times, "precipitation": [4.0] * len(times)},
            },
        )

    obs = await run_weather_poll(db_session, transport=httpx.MockTransport(handler))
    weather.cache.observation = None
    assert obs.precipitation_24h_mm == 96.0  # 24 hourly values of 4 mm up to now
    probs = await _probs(db_session)
    assert probs[1] > 0.5


async def test_dry_weather_poll_leaves_probabilities(trained_model, db_session):
    before = await _probs(db_session)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"current": {"precipitation": 0.0}})

    await run_weather_poll(db_session, transport=httpx.MockTransport(handler))
    weather.cache.observation = None
    assert await _probs(db_session) == before


async def test_model_info_endpoint(trained_model, client):
    r = await client.get("/api/admin/model", headers=ADMIN_HEADERS)
    assert r.status_code == 200
    assert r.json()["loaded"] is True and r.json()["training_samples_count"] == 3000


@pytest.fixture
async def reset_trained_at(db_engine):
    yield
    async with db_engine.begin() as conn:
        await conn.execute(text("UPDATE ai_field_verifications SET trained_at = NULL"))


async def test_retrain_endpoint_trains_reloads_and_rescores(
    model_dir, client, db_session, reset_trained_at
):
    assert not ml_predictor.get_predictor().loaded
    await set_weather(db_session, precipitation=25.0)
    r = await client.post("/api/admin/retrain-model", headers=ADMIN_HEADERS)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"]["loaded"] is True
    assert body["model"]["real_samples_count"] == 8  # the seeded verifications
    assert body["model"]["training_samples_count"] == 5008
    assert body["model"]["f1_score"] is not None
    assert body["segments_rescored"] == 6
    assert (model_dir / "flood_xgb_latest.json").exists()
    assert (model_dir / "flood_xgb_latest.meta.json").exists()
    assert ml_predictor.get_predictor().loaded  # hot-reloaded in this process
    stored = (await db_session.execute(text("SELECT meta FROM ml_models"))).scalars().all()
    assert [m["training_samples_count"] for m in stored] == [5008]


async def test_restore_model_from_db(trained_model, db_session, tmp_path, monkeypatch):
    await db_session.execute(text("DELETE FROM ml_models"))
    await ml_predictor.save_model_to_db(db_session)
    # A fresh instance with an empty disk, as after a restart on an ephemeral host.
    monkeypatch.setattr(get_settings(), "model_path", tmp_path / "fresh" / "flood_xgb_latest.json")
    monkeypatch.setattr(ml_predictor, "_predictor", None)
    assert not ml_predictor.get_predictor().loaded
    assert await ml_predictor.restore_model_from_db(db_session) is True
    assert ml_predictor.get_predictor().loaded
    assert ml_predictor.get_predictor().meta["training_samples_count"] == 3000
    assert await ml_predictor.restore_model_from_db(db_session) is False  # already current


async def test_retrain_requires_admin_key(client):
    assert (await client.post("/api/admin/retrain-model")).status_code == 401
