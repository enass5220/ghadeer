from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.queries import (
    ai_risk_features,
    known_spot_features,
    report_features,
    risky_segment_features,
)
from app.schemas import FeatureCollection, HazardCollection
from services.weather import is_raining_now

router = APIRouter(prefix="/hazards", tags=["hazards"])


@router.get("/active", response_model=HazardCollection)
async def active_hazards(
    vehicle_tier: int | None = Query(
        None, ge=1, le=3, description="1 low sedan, 2 crossover/SUV, 3 truck/4x4"
    ),
    session: AsyncSession = Depends(get_session),
) -> HazardCollection:
    """All active flood reports, plus risky road segments.

    While the latest fresh weather observation says it is raining: segments with
    basin_risk_score > 75 or ai_flood_probability >= 0.70. At any time: segments whose
    24 h rain forecast gives forecast_flood_probability >= 0.70 (risk_reason 'forecast',
    shown to drivers as "possible flooding"), until 2 hours after their worst forecast hour.

    vehicle_tier hides reports that vehicle can drive through: a report is kept when its
    vehicle_clearance_min is above the tier, or when it is impassable (severity 3).
    Segment hazards have no measured depth, so they are shown to every tier.
    """
    where, params = "TRUE", {}
    if vehicle_tier is not None:
        where = "vehicle_clearance_min > :tier OR severity_level = 3"
        params = {"tier": vehicle_tier}
    reports = await report_features(session, where, params)
    raining = await is_raining_now(session)
    features = reports.features + (await risky_segment_features(session, raining)).features
    return HazardCollection(features=features, is_raining=raining)


@router.get("/ai-risk", response_model=HazardCollection)
async def ai_risk(session: AsyncSession = Depends(get_session)) -> HazardCollection:
    """The AI's flood risk per road for the driver map (read-only, public): forecast_risk
    for the next 24 h, now_risk while it rains, and confirmed when people report water on
    that road now. The operators' notes and field-check details are not included."""
    raining = await is_raining_now(session)
    features = (await ai_risk_features(session, raining)).features
    return HazardCollection(features=features, is_raining=raining)


@router.get("/known-spots", response_model=FeatureCollection)
async def known_spots(session: AsyncSession = Depends(get_session)) -> FeatureCollection:
    """Every place people reported or operators confirmed flooded, kept for good after the
    reports are cleared: a reference layer for the map. Each point has max_severity,
    times_reported, times_confirmed_flooded, last_flooded_at and active_now (water on the
    live map there right now)."""
    return await known_spot_features(session)
