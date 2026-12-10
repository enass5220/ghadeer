import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

SourceType = Literal[
    "crowd_report", "traffic_anomaly", "historical_basin", "ai_prediction", "external_feed"
]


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
    segment_id: int | None = Field(
        default=None,
        description="Road the driver is confirming (an AI-flagged road): linked when it is "
        "within the snap distance of the pin, otherwise the nearest road is used",
    )


class ReportVerify(BaseModel):
    """confirm: still flooded. dry: the water is gone. deny: it was never flooded."""

    action: Literal["confirm", "dry", "deny"]


class SegmentFeedback(BaseModel):
    """A driver's answer on an AI-flagged road with no report: dry now, or a wrong alert."""

    action: Literal["dry", "deny"]


class SegmentFeedbackOut(BaseModel):
    feedback_id: uuid.UUID
    segment_id: int
    action: str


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
    road_name: str | None = None
    road_name_source: str | None = None


class StreetNameOut(BaseModel):
    """The OpenStreetMap street name at a point; road_name is null when none is known."""

    road_name: str | None
    source: Literal["osm_road", "nominatim"] | None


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
    precipitation_24h_mm: float | None = None
    precipitation_3h_mm: float | None = None
    precipitation_72h_mm: float | None = None
    wind_speed_10m_kmh: float | None = None
    wind_direction_10m_deg: float | None = None
    is_raining: bool
    is_stale: bool


class ForecastStatus(BaseModel):
    """The latest 24 h rain forecast the roads were scored on."""

    fetched_at: datetime
    horizon_hours: int
    total_mm: float
    peak_1h_mm: float
    peak_rain_at: datetime | None
    first_rain_at: datetime | None
    wet_hours: int
    segments_scored: int
    is_stale: bool = Field(description="Older than 3 hours: the server was asleep")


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


class AdminStats(BaseModel):
    rainfall_mm_h: float | None
    active_hazards: int
    unverified_ai_alerts: int
    ground_truth_samples: int
    samples_ready_for_training: int


class ModelInfo(BaseModel):
    loaded: bool
    model_path: str
    trained_at: str | None = None
    training_samples_count: int | None = None
    real_samples_count: int | None = None
    real_positive_count: int | None = None
    crowd_report_samples_count: int | None = None
    hard_negative_samples_count: int | None = None
    terrain_prototype_count: int | None = None
    f1_score: float | None = None
    precision: float | None = None
    recall: float | None = None
    feature_importances: dict[str, float] | None = None
    error: str | None = None


class RetrainResult(BaseModel):
    model: ModelInfo
    segments_rescored: int
    log_tail: str


class AdminOverview(BaseModel):
    weather: WeatherStatus | None
    is_raining: bool
    stats: AdminStats
    active_reports: FeatureCollection
    traffic_anomalies: FeatureCollection = Field(
        description="Unconfirmed traffic anomaly reports awaiting field confirmation"
    )
    high_probability_segments: FeatureCollection
    forecast: ForecastStatus | None = None
    field_check_segments: FeatureCollection = Field(
        description="Roads most likely to flood now or in the next 24 h, worst first, "
        "not field-checked in the last 6 hours"
    )
    recheck_segments: FeatureCollection = Field(
        default_factory=lambda: FeatureCollection(features=[]),
        description="Roads with a flood spot on the map nobody has confirmed for 12+ hours",
    )
    needs_verification_segments: FeatureCollection = Field(
        description="AI probability >= 0.70 and no field check in the last 6 hours"
    )
    known_spots: FeatureCollection = Field(
        default_factory=lambda: FeatureCollection(features=[]),
        description="Every place people reported or operators confirmed flooded, kept after "
        "the reports are cleared (reference layer)",
    )
    recent_verifications: list[VerificationOut]
    model: ModelInfo


class VerificationPage(BaseModel):
    items: list[VerificationOut]
    total: int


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
    severity_level: Literal[1, 2, 3] = Field(
        default=2,
        description="Flooded: water depth (1 shallow, 2 curb-high, 3 impassable). Sets the "
        "report created on a road with none; when given, also updates linked reports",
    )
    admin_notes: str | None = None
    verified_by: str | None = Field(default=None, max_length=100)


class FieldVerifyOut(BaseModel):
    verification: VerificationOut
    updated_report_ids: list[uuid.UUID]
    closed_report_ids: list[uuid.UUID]
    # the permanent known flood spot a "flooded" check was recorded into (migration 011)
    known_spot_id: uuid.UUID | None = None
