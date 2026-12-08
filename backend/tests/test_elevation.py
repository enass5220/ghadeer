"""Basin score math and the Open-Meteo elevation client (network mocked)."""

import math

import httpx
import pytest

from services.elevation import (
    compute_basin_metrics,
    fetch_elevations,
    haversine_m,
    ring_points,
    sample_line,
    score_segment_coords,
)


def test_basin_formula_by_hand():
    # Lowest point 9.2 m, highest 14.9 m, 200 m long, surroundings average 13.0 m.
    m = compute_basin_metrics([14.9, 11.1, 9.2, 12.9, 14.7], 200.0, [13.0, 12.0, 14.0])
    assert m.delta_h == pytest.approx(5.7)
    assert m.steepness_ratio == pytest.approx(5.7 / 200)
    assert m.depression_depth == pytest.approx(13.0 - 9.2)
    expected = 20 * (13.0 - 9.2) + 300 * 5.7 / 200
    assert m.basin_score == pytest.approx(round(expected, 2))  # 84.55: past the 75 cutoff


def test_short_segment_length_floored_at_dem_resolution():
    # 10 m piece across a 1 m step: steepness counts as 1/90, not 1/10.
    m = compute_basin_metrics([10.0, 11.0], 10.0, [10.0])
    assert m.steepness_ratio == pytest.approx(0.1)
    assert m.basin_score == pytest.approx(round(300 / 90, 2))


def test_misrata_scale_cutoffs():
    flat = [10.0, 10.0]
    assert compute_basin_metrics(flat, 250.0, [13.5]).basin_score < 75  # 3.5 m sag: 70
    assert compute_basin_metrics(flat, 250.0, [14.0]).basin_score > 75  # 4 m sag: 80
    assert compute_basin_metrics(flat, 250.0, [15.0]).basin_score == 100.0


def test_basin_score_clamped_to_100():
    m = compute_basin_metrics([0.0, 200.0], 100.0, [500.0])
    assert m.basin_score == 100.0


def test_basin_score_clamped_to_0_on_a_crest():
    # Segment sits above its surroundings: negative depression, score floors at 0.
    m = compute_basin_metrics([20.0, 20.2, 20.0], 300.0, [10.0, 11.0])
    assert m.depression_depth < 0
    assert m.basin_score == 0.0


def test_flat_road_scores_only_its_depression():
    m = compute_basin_metrics([10.0, 10.0, 10.0], 500.0, [12.0])
    assert m.delta_h == 0 and m.steepness_ratio == 0
    assert m.basin_score == pytest.approx(40.0)


@pytest.mark.parametrize(
    ("elev", "length", "neigh"), [([], 10.0, [1.0]), ([1.0], 0.0, [1.0]), ([1.0], 10.0, [])]
)
def test_basin_invalid_input(elev, length, neigh):
    with pytest.raises(ValueError):
        compute_basin_metrics(elev, length, neigh)


def test_sample_line_spacing_and_ends():
    coords = [(15.06900, 32.35670), (15.07000, 32.35600), (15.07100, 32.35530)]
    samples = sample_line(coords, spacing_m=20)
    total = haversine_m(coords[0], coords[1]) + haversine_m(coords[1], coords[2])
    assert samples[0] == (0.0, coords[0])
    assert samples[-1][0] == pytest.approx(total, abs=0.1)
    assert samples[-1][1] == pytest.approx(coords[-1])
    gaps = [b[0] - a[0] for a, b in zip(samples, samples[1:], strict=False)]
    assert max(gaps) <= 20.0


def test_ring_points_radius():
    center = (15.0925, 32.3754)
    for p in ring_points(center, 150, 8):
        assert haversine_m(center, p) == pytest.approx(150, rel=0.01)


def _elevation_transport(elevation_of):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        lats = [float(v) for v in request.url.params["latitude"].split(",")]
        lons = [float(v) for v in request.url.params["longitude"].split(",")]
        calls.append(len(lats))
        return httpx.Response(
            200,
            json={"elevation": [elevation_of(lo, la) for lo, la in zip(lons, lats, strict=True)]},
        )

    return httpx.MockTransport(handler), calls


async def test_fetch_elevations_chunks_by_100():
    transport, calls = _elevation_transport(lambda lon, lat: 5.0)
    out = await fetch_elevations([(0.0, i / 1000) for i in range(250)], transport)
    assert len(out) == 250 and calls == [100, 100, 50]


async def test_score_segment_on_synthetic_bowl():
    # A bowl 6 m deep centred on the segment's midpoint; flat 15 m terrain around it.
    coords = [(15.06900, 32.35670), (15.07100, 32.35530)]
    mid = ((coords[0][0] + coords[1][0]) / 2, (coords[0][1] + coords[1][1]) / 2)

    def terrain(lon, lat):
        d = haversine_m(mid, (lon, lat))
        return 15.0 - 6.0 * max(0.0, 1 - d / 100) if d < 100 else 15.0

    transport, _ = _elevation_transport(terrain)
    result = await score_segment_coords(coords, transport=transport)
    # The bowl bottom falls between 20 m samples, so the lowest sample sits slightly higher.
    assert result.min_elevation == pytest.approx(9.0, abs=0.7)
    assert result.neighborhood_avg_m == pytest.approx(15.0)
    assert result.metrics.depression_depth == pytest.approx(6.0, abs=0.7)
    assert result.profile[0]["dist_m"] == 0.0
    expected = min(
        100.0,
        20 * result.metrics.depression_depth
        + 300 * result.metrics.delta_h / max(result.length_m, 90.0),
    )
    assert result.metrics.basin_score == pytest.approx(expected, abs=0.01)
    assert not math.isnan(result.metrics.basin_score)
