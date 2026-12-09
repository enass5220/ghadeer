"""Wind at 10 m from Open-Meteo, stored with each weather poll (migration 011)."""

import httpx

from services import weather
from services.scheduler import run_weather_poll


async def test_poll_stores_wind(client, db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        current = request.url.params["current"]
        assert "wind_speed_10m" in current and "wind_direction_10m" in current
        assert request.url.params["wind_speed_unit"] == "kmh"
        return httpx.Response(
            200,
            json={
                "current": {
                    "precipitation": 1.2,
                    "rain": 1.2,
                    "soil_moisture_0_to_1cm": 0.3,
                    "wind_speed_10m": 41.4,
                    "wind_direction_10m": 23,
                }
            },
        )

    obs = await run_weather_poll(db_session, transport=httpx.MockTransport(handler))
    assert obs.wind_speed_10m_kmh == 41.4 and obs.wind_direction_10m_deg == 23
    stored = await weather.latest_observation(db_session)
    assert stored["wind_speed_10m_kmh"] == 41.4 and stored["wind_direction_10m_deg"] == 23
    weather.cache.observation = None


async def test_poll_without_wind_still_works(db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"current": {"precipitation": 0.0}})

    obs = await run_weather_poll(db_session, transport=httpx.MockTransport(handler))
    assert obs.wind_speed_10m_kmh is None and obs.wind_direction_10m_deg is None
    stored = await weather.latest_observation(db_session)
    assert stored["wind_speed_10m_kmh"] is None
    weather.cache.observation = None
