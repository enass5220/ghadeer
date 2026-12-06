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


class ReportCreate(BaseModel):
    """A citizen's flood report from the PWA."""

    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    severity_level: int = Field(ge=1, le=3, description="1 shallow, 2 curb-high, 3 impassable")
    vehicle_clearance_min: int = Field(default=1, ge=1, le=3)


class ReportVote(BaseModel):
    confirm: bool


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


class VerificationCreate(BaseModel):
    segment_id: int
    predicted_risk_score: float | None = Field(default=None, ge=0, le=100)
    precipitation_1h_mm: float | None = Field(default=None, ge=0)
    precipitation_24h_mm: float | None = Field(default=None, ge=0)
    actual_verified_state: bool
    admin_notes: str | None = None
    verified_by: str | None = Field(default=None, max_length=100)


class VerificationOut(VerificationCreate):
    verification_id: uuid.UUID
    verified_at: datetime | None
