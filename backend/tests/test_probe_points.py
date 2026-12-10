"""Flood-spot probe: link parsing and a full offline run on the import fixture."""

import json

import httpx

from scripts import probe_points as probe
from tests.test_osm_import import FIXTURE, NODES, open_meteo


def test_parse_point_forms():
    url = (
        "https://www.google.com/maps/place/32.335607,15.105155/data=!4m6!3m5!1s0!7e2"
        "!8m2!3d32.3356066!4d15.1051549"
    )
    assert probe.parse_point(url) == (15.1051549, 32.3356066)
    assert probe.parse_point("https://www.google.com/maps/@32.37,15.09,17z") == (15.09, 32.37)
    assert probe.parse_point(" 32.1, 15.2 ") == (15.2, 32.1)
    assert probe.parse_point("https://maps.app.goo.gl/abc") is None


def test_resolve_short_link_by_redirect():
    def handler(request):
        if request.url.host == "maps.app.goo.gl":
            return httpx.Response(
                302, headers={"location": "https://www.google.com/maps/place/32.5,15.25/x"}
            )
        raise AssertionError("must not follow the redirect")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert probe.resolve_point("https://maps.app.goo.gl/abc", client) == (15.25, 32.5)


def test_point_segment_distance():
    line = [NODES[1], NODES[3]]
    assert probe.point_segment_distance_m(NODES[2], line) < 1
    assert 320 < probe.point_segment_distance_m(NODES[4], line) < 340


def test_probe_end_to_end(tmp_path, monkeypatch, capsys):
    transport, _ = open_meteo()
    real = httpx.Client
    monkeypatch.setattr(probe.httpx, "Client", lambda **kw: real(transport=transport, **kw))
    src = tmp_path / "o.json"
    src.write_text(json.dumps(FIXTURE), encoding="utf-8")
    lat, lon = NODES[2][1], NODES[2][0]
    assert probe.main([f"{lat},{lon}", "--overpass-file", str(src), "--dem", "open-meteo"]) == 0
    out = capsys.readouterr().out
    assert "4 main-road segments" in out and "within 300 m" in out
    assert "0 m away: way" in out and "9x9 DEM grid" in out
