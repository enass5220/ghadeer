"""Street names for flood pins: OSM road network first, Nominatim (rate-limited) second."""

import httpx
import pytest

from app.config import get_settings
from services import street_names
from services.street_names import (
    USER_AGENT,
    NominatimClient,
    is_real_name,
    resolve_street_name,
    street_from_nominatim,
)

UNDERPASS = (32.35600, 15.07000)  # (lat, lng) middle of seed segment 1
FAR_AWAY = (32.10000, 14.50000)  # desert, no imported road anywhere near


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def nominatim(handler, clock: FakeClock | None = None) -> NominatimClient:
    clock = clock or FakeClock()
    return NominatimClient(
        "https://nominatim.example/reverse",
        transport=httpx.MockTransport(handler),
        clock=clock,
        sleep=clock.sleep,
    )


def road_reply(name: str = "شارع طرابلس"):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"category": "highway", "address": {"road": name}})

    return handler


# ------------------------------------------------------------------- parsing


def test_street_from_nominatim_prefers_address_road():
    assert street_from_nominatim({"address": {"road": "شارع بنغازي", "city": "مصراتة"}}) == (
        "شارع بنغازي"
    )
    assert street_from_nominatim({"address": {"pedestrian": "Souq lane"}}) == "Souq lane"
    assert street_from_nominatim({"category": "highway", "name": "N1", "address": {}}) == "N1"
    # a building or a city is not a street
    assert street_from_nominatim({"category": "building", "name": "Mall", "address": {}}) is None
    assert street_from_nominatim({"error": "Unable to geocode"}) is None


def test_unnamed_import_labels_are_not_names():
    assert is_real_name("شارع بنغازي")
    assert not is_real_name("Unnamed residential road")
    assert not is_real_name(None) and not is_real_name("  ")


# ------------------------------------------------------------------- client


async def test_request_follows_nominatim_policy():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"address": {"road": "شارع طرابلس"}})

    assert await nominatim(handler).street_name(32.37, 15.09) == "شارع طرابلس"
    (req,) = seen
    assert req.headers["User-Agent"] == USER_AGENT
    assert "@" not in USER_AGENT  # generic: no personal contact details
    assert req.url.params["format"] == "jsonv2"
    assert req.url.params["accept-language"] == "ar"


async def test_one_request_per_second_and_cache():
    clock = FakeClock()
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"address": {"road": f"Street {calls}"}})

    client = nominatim(handler, clock)
    assert await client.street_name(32.0, 15.0) == "Street 1"
    assert await client.street_name(32.00001, 15.00001) == "Street 1"  # cached, ~1 m away
    assert calls == 1 and clock.slept == []

    clock.now += 0.3
    assert await client.street_name(32.1, 15.1) == "Street 2"
    assert clock.slept == [pytest.approx(0.7)]  # waited out the rest of the second

    clock.now += 5
    assert await client.street_name(32.2, 15.2) == "Street 3"
    assert len(clock.slept) == 1  # no wait needed after 5 s


async def test_failures_return_none_and_are_retried_later():
    status = 503

    def handler(request: httpx.Request) -> httpx.Response:
        if status != 200:
            return httpx.Response(status)
        return httpx.Response(200, json={"address": {"road": "شارع قرطبة"}})

    client = nominatim(handler)
    assert await client.street_name(32.3, 15.1) is None
    status = 200
    assert await client.street_name(32.3, 15.1) == "شارع قرطبة"


# ------------------------------------------------------------------- with the database


@pytest.fixture
def nominatim_on(monkeypatch):
    """Enable the Nominatim fallback with a fake service; returns the fake client."""
    monkeypatch.setattr(get_settings(), "nominatim_enabled", True)
    fake = nominatim(road_reply("شارع الصحراء"))
    monkeypatch.setattr(street_names, "_client", fake)
    return fake


async def test_name_from_imported_road_needs_no_network(db_session, nominatim_on):
    name, source = await resolve_street_name(db_session, *UNDERPASS)
    assert name == "Coastal Highway underpass (Airport Road junction)"
    assert source == "osm_road"
    assert nominatim_on.requests_made == 0


async def test_far_pin_falls_back_to_nominatim(db_session, nominatim_on):
    assert await resolve_street_name(db_session, *FAR_AWAY) == ("شارع الصحراء", "nominatim")


async def test_no_name_when_nominatim_disabled(db_session):
    assert await resolve_street_name(db_session, *FAR_AWAY) == (None, None)


async def test_street_name_endpoint(client, nominatim_on):
    r = await client.get(
        "/api/reports/street-name", params={"lat": UNDERPASS[0], "lng": UNDERPASS[1]}
    )
    assert r.status_code == 200
    assert r.json()["source"] == "osm_road"
    r = await client.get("/api/reports/street-name", params={"lat": 95, "lng": 15})
    assert r.status_code == 422


async def test_report_far_from_driver_and_roads_is_accepted_with_street(client, nominatim_on):
    """A pin anywhere on the map is a valid report; it keeps the OSM street name."""
    lat, lng = FAR_AWAY
    r = await client.post("/api/reports", json={"lat": lat, "lng": lng, "severity_level": 2})
    assert r.status_code == 201
    body = r.json()
    assert body["segment_id"] is None
    assert (body["road_name"], body["road_name_source"]) == ("شارع الصحراء", "nominatim")

    fc = (await client.get("/api/hazards/active")).json()
    mine = [f for f in fc["features"] if f["properties"].get("report_id") == body["report_id"]]
    assert mine and mine[0]["properties"]["road_name"] == "شارع الصحراء"


async def test_report_on_imported_road_keeps_its_name(client):
    lat, lng = UNDERPASS
    r = await client.post("/api/reports", json={"lat": lat, "lng": lng, "severity_level": 1})
    assert r.status_code == 201
    assert r.json()["road_name"] == "Coastal Highway underpass (Airport Road junction)"
    assert r.json()["road_name_source"] == "osm_road"
