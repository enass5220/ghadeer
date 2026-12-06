import pytest
from pydantic import ValidationError

from app.geo import rows_to_feature_collection
from app.main import app
from app.schemas import ReportCreate


def test_routes_registered():
    paths = set(app.openapi()["paths"])
    assert {
        "/api/health",
        "/api/segments",
        "/api/reports/active",
        "/api/reports",
        "/api/verifications",
    } <= paths


@pytest.mark.parametrize("severity", [0, 4])
def test_report_severity_bounds(severity):
    with pytest.raises(ValidationError):
        ReportCreate(lon=0, lat=0, severity_level=severity)


def test_feature_collection():
    fc = rows_to_feature_collection(
        [{"geometry": {"type": "Point", "coordinates": [1, 2]}, "segment_id": 7}]
    )
    assert fc.features[0].properties == {"segment_id": 7}
    assert fc.features[0].geometry["type"] == "Point"
