import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

SourceType = Literal["crowd_report", "traffic_anomaly", "historical_basin", "ai_prediction"]


class Feature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict[str, Any]
    properties: dict[str, Any]


class FeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[Feature]


class HazardCollection(FeatureCollection):
    is_raining: bool


# ---- reports -----------------------------------------------------------------


class ReportCreate(BaseModel):
    """A driver's flood pin from the PWA."""

    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    severity_level: Literal[1, 2, 3] = Field(
        description="1 shallow/splashing, 2 curb-high/sedan risk, 3 impassable/stalled"
    )


class ReportVerify(BaseModel):
    action: Literal["confirm", "deny"]


class ReportOut(BaseModel):
    report_id: uuid.UUID
    segment_id: int | None
    severity_level: int
    vehicle_clearance_min: int | None
    confidence_score: float | None
    source_type: str
    confirmations_count: int | None
    denials_count: int | None
    is_active: bool | None
    created_at: datetime | None
    last_confirmed_at: datetime | None


# ---- telemetry ---------------------------------------------------------------


class TelemetryPing(BaseModel):
    """Anonymous speed sample: no device or user identifiers are accepted or stored."""

    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    speed_kmh: float = Field(ge=0, le=300)


class TelemetryAck(BaseModel):
    matched: bool
    segment_id: int | None


# ---- admin -------------------------------------------------------------------


class WeatherStatus(BaseModel):
    observed_at: datetime
    latitude: float
    longitude: float
    precipitation_mm_h: float
    rain_mm_h: float | None
    soil_moisture_m3m3: float | None
    is_raining: bool
    is_stale: bool


class VerificationOut(BaseModel):
    verification_id: uuid.UUID
    segment_id: int | None
    report_id: uuid.UUID | None
    predicted_risk_score: float | None
    precipitation_1h_mm: float | None
    precipitation_24h_mm: float | None
    actual_verified_state: bool
    admin_notes: str | None
    verified_at: datetime | None
    verified_by: str | None
    ready_for_training: bool


class AdminOverview(BaseModel):
    weather: WeatherStatus | None
    is_raining: bool
    active_reports: FeatureCollection
    traffic_anomalies: FeatureCollection
    high_probability_segments: FeatureCollection
    recent_verifications: list[VerificationOut]


class FieldVerifyCreate(BaseModel):
    segment_id: int
    report_id: uuid.UUID | None = Field(
        default=None, description="Report checked on site; default: all active ones on the segment"
    )
    actual_verified_state: bool = Field(description="TRUE flooded, FALSE false alarm / clear")
    predicted_risk_score: float | None = Field(
        default=None, ge=0, le=100, description="Default: segment's AI probability x 100"
    )
    precipitation_1h_mm: float | None = Field(
        default=None, ge=0, description="Default: latest fresh weather observation"
    )
    precipitation_24h_mm: float | None = Field(default=None, ge=0)
    admin_notes: str | None = None
    verified_by: str | None = Field(default=None, max_length=100)


class FieldVerifyOut(BaseModel):
    verification: VerificationOut
    updated_report_ids: list[uuid.UUID]
    closed_report_ids: list[uuid.UUID]
