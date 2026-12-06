"""ORM models mirroring database/migrations/*.sql.

The SQL migration is the source of truth for the schema; these models never
create tables themselves.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    Double,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql import func


class Base(DeclarativeBase):
    pass


class RoadSegment(Base):
    __tablename__ = "road_segments"

    segment_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    road_name: Mapped[str | None] = mapped_column(String(255))
    geom = mapped_column(Geometry("LINESTRING", srid=4326, spatial_index=False), nullable=False)
    elevation_profile: Mapped[list[dict] | None] = mapped_column(JSONB)
    min_elevation: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    max_elevation: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    baseline_speed_kmh: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), server_default="50.0")
    basin_risk_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), server_default="0.0")
    ai_flood_probability: Mapped[Decimal | None] = mapped_column(
        Numeric(4, 3), server_default="0.000"
    )


class FloodReport(Base):
    __tablename__ = "flood_reports"

    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    segment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("road_segments.segment_id", ondelete="SET NULL")
    )
    geom = mapped_column(Geometry("POINT", srid=4326, spatial_index=False), nullable=False)
    severity_level: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    vehicle_clearance_min: Mapped[int | None] = mapped_column(SmallInteger, server_default="1")
    confidence_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), server_default="60.0")
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    confirmations_count: Mapped[int | None] = mapped_column(Integer, server_default="1")
    denials_count: Mapped[int | None] = mapped_column(Integer, server_default="0")
    created_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )
    last_confirmed_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )
    is_active: Mapped[bool | None] = mapped_column(Boolean, server_default="true")
    confidence_updated_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )


class UserTelemetry(Base):
    __tablename__ = "user_telemetry"

    telemetry_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    segment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("road_segments.segment_id", ondelete="CASCADE")
    )
    recorded_speed_kmh: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    recorded_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )


class AIFieldVerification(Base):
    __tablename__ = "ai_field_verifications"

    verification_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    segment_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("road_segments.segment_id", ondelete="CASCADE")
    )
    predicted_risk_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    precipitation_1h_mm: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    precipitation_24h_mm: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    actual_verified_state: Mapped[bool] = mapped_column(Boolean, nullable=False)
    admin_notes: Mapped[str | None] = mapped_column(Text)
    verified_at: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )
    verified_by: Mapped[str | None] = mapped_column(String(100))
    report_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("flood_reports.report_id", ondelete="SET NULL")
    )
    ready_for_training: Mapped[bool] = mapped_column(Boolean, server_default="true")
    trained_at: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True))


class WeatherObservation(Base):
    __tablename__ = "weather_observations"

    observation_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    observed_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )
    latitude: Mapped[float] = mapped_column(Double, nullable=False)
    longitude: Mapped[float] = mapped_column(Double, nullable=False)
    precipitation_mm_h: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    rain_mm_h: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    soil_moisture_m3m3: Mapped[Decimal | None] = mapped_column(Numeric(5, 3))
    is_raining: Mapped[bool] = mapped_column(Boolean, nullable=False)
