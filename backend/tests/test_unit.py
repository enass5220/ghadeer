import pytest
from pydantic import ValidationError

from app.geo import rows_to_feature_collection
from app.main import app
from app.routers.reports import clearance_for_severity
from app.schemas import ReportCreate, TelemetryPing


def test_routes_registered():
    paths = set(app.openapi()["paths"])
    assert {
        "/api/health",
        "/api/hazards/active",
        "/api/reports",
        "/api/reports/{report_id}/verify",
        "/api/telemetry",
        "/api/admin/overview",
        "/api/admin/field-verify",
        "/api/segments",
        "/api/admin/model",
        "/api/admin/retrain-model",
        "/api/admin/verifications",
        "/api/admin/reports/{report_id}/close",
    } <= paths


@pytest.mark.parametrize("severity", [0, 4])
def test_report_severity_bounds(severity):
    with pytest.raises(ValidationError):
        ReportCreate(lat=0, lng=0, severity_level=severity)


@pytest.mark.parametrize(("severity", "tier"), [(1, 1), (2, 2), (3, 3)])
def test_severity_to_vehicle_tier(severity, tier):
    assert clearance_for_severity(severity) == tier


def test_telemetry_rejects_negative_speed():
    with pytest.raises(ValidationError):
        TelemetryPing(lat=0, lng=0, speed_kmh=-1)


def test_feature_collection():
    fc = rows_to_feature_collection(
        [{"geometry": {"type": "Point", "coordinates": [1, 2]}, "segment_id": 7}]
    )
    assert fc.features[0].properties == {"segment_id": 7}
    assert fc.features[0].geometry["type"] == "Point"
