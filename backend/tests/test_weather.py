from datetime import UTC, datetime, timedelta

import httpx

from app.scheduler import fetch_precipitation


async def test_fetch_precipitation_sums_last_24h():
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    times = [(now + timedelta(hours=h)).strftime("%Y-%m-%dT%H:00") for h in range(-30, 6)]
    # 1 mm every past hour, 9 mm in the current hour, future hours must be ignored.
    values = [1.0] * 30 + [9.0] + [50.0] * 5

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["latitude"] == "29.76"
        return httpx.Response(200, json={"hourly": {"time": times, "precipitation": values}})

    rain = await fetch_precipitation(29.76, -95.37, transport=httpx.MockTransport(handler))
    assert rain == {"precipitation_1h_mm": 9.0, "precipitation_24h_mm": 9.0 + 23.0}
