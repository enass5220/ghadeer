import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_session
from app.queries import (
    AI_PROBABILITY_HAZARD_FROM,
    FORECAST_PARAMS,
    UNCONFIRMED_MACHINE_REPORT,
    current_risk_sql,
    field_check_segments,
    known_spot_features,
    recheck_segments,
    report_features,
    segment_features,
    segments_needing_verification,
)
from app.routers.reports import REPORT_COLUMNS
from app.schemas import (
    AdminOverview,
    AdminStats,
    FeatureCollection,
    FieldVerifyCreate,
    FieldVerifyOut,
    ForecastStatus,
    ModelInfo,
    ReportOut,
    RetrainResult,
    VerificationOut,
    VerificationPage,
)
from app.security import require_admin_key
from services import mawasim, ml_predictor, scheduler
from services.weather import latest_forecast, latest_observation

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_key)])

# A forecast older than this is flagged stale (the free host slept and stopped refreshing).
FORECAST_STALE_AFTER = timedelta(hours=3)


def forecast_status(row: dict | None) -> ForecastStatus | None:
    if row is None:
        return None
    return ForecastStatus(
        **row, is_stale=datetime.now(UTC) - row["fetched_at"] > FORECAST_STALE_AFTER
    )


VERIFICATION_COLUMNS = """
    verification_id, segment_id, report_id, predicted_risk_score::float,
    precipitation_1h_mm::float, precipitation_24h_mm::float, actual_verified_state,
    admin_notes, verified_at, verified_by, ready_for_training
"""


@router.get("/overview", response_model=AdminOverview)
async def overview(session: AsyncSession = Depends(get_session)) -> AdminOverview:
    """Everything the command center needs in one call."""
    weather = await latest_observation(session)
    verifications = await session.execute(
        text(
            f"SELECT {VERIFICATION_COLUMNS} FROM ai_field_verifications "
            "ORDER BY verified_at DESC LIMIT 25"
        )
    )
    active = await report_features(session)
    anomalies = await report_features(
        session, f"source_type = 'traffic_anomaly' AND ({UNCONFIRMED_MACHINE_REPORT})"
    )
    needs_verification = await segments_needing_verification(session)
    samples = (
        await session.execute(
            text(
                "SELECT COUNT(*) AS total, "
                "COUNT(*) FILTER (WHERE ready_for_training AND trained_at IS NULL) AS ready "
                "FROM ai_field_verifications"
            )
        )
    ).one()
    fresh = weather is not None and not weather["is_stale"]
    return AdminOverview(
        weather=weather,
        is_raining=bool(fresh and weather["is_raining"]),
        stats=AdminStats(
            rainfall_mm_h=weather["precipitation_mm_h"] if fresh else None,
            active_hazards=len(active.features),
            unverified_ai_alerts=len(anomalies.features) + len(needs_verification.features),
            ground_truth_samples=samples.total,
            samples_ready_for_training=samples.ready,
        ),
        active_reports=active,
        traffic_anomalies=anomalies,
        high_probability_segments=await segment_features(
            session, "ai_flood_probability >= :ai_cut", {"ai_cut": AI_PROBABILITY_HAZARD_FROM}
        ),
        forecast=forecast_status(await latest_forecast(session)),
        field_check_segments=await field_check_segments(
            session, bool(fresh and weather["is_raining"])
        ),
        recheck_segments=await recheck_segments(session),
        needs_verification_segments=needs_verification,
        known_spots=await known_spot_features(session, include_notes=True),
        recent_verifications=[VerificationOut(**r) for r in verifications.mappings()],
        model=ModelInfo(**ml_predictor.get_predictor().info()),
    )


@router.get("/known-spots", response_model=FeatureCollection)
async def admin_known_spots(session: AsyncSession = Depends(get_session)) -> FeatureCollection:
    """Known flood spots with the operators' and citizens' notes (the public feed omits them)."""
    return await known_spot_features(session, include_notes=True)


@router.post("/forecast/refresh", response_model=ForecastStatus)
async def refresh_forecast(session: AsyncSession = Depends(get_session)) -> ForecastStatus:
    """Fetch the 24 h rain forecast now and rescore every road on it."""
    try:
        await scheduler.run_forecast(session)
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, detail=f"Rain forecast unavailable: {exc}") from exc
    await session.commit()
    status = forecast_status(await latest_forecast(session))
    assert status is not None
    return status


@router.post("/mawasim/backfill")
async def mawasim_backfill(
    days: float = Query(60, gt=1, le=365), session: AsyncSession = Depends(get_session)
) -> dict[str, int]:
    """Load older Mawasim reports (up to `days` back) as past, inactive hazards."""
    try:
        result = await mawasim.run_backfill(session, days)
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, detail=f"Mawasim unavailable: {exc}") from exc
    await session.commit()
    return result.as_dict()


@router.get("/model", response_model=ModelInfo)
async def model_info() -> ModelInfo:
    return ModelInfo(**ml_predictor.get_predictor().info())


@router.post("/retrain-model", response_model=RetrainResult)
async def retrain_model(session: AsyncSession = Depends(get_session)) -> RetrainResult:
    """Retrain on synthetic bootstrap + all verified labels, hot-reload, and rescore if raining."""
    try:
        info, log_tail = await ml_predictor.retrain()
    except ml_predictor.RetrainError as exc:
        status = 409 if "already in progress" in str(exc) else 500
        raise HTTPException(status, detail=str(exc)) from exc
    await ml_predictor.save_model_to_db(session)  # survives restarts on ephemeral disks
    await session.commit()
    rescored = 0
    weather = await latest_observation(session)
    if weather and weather["is_raining"] and not weather["is_stale"]:
        rescored = await ml_predictor.score_segments(
            session,
            ml_predictor.RainInputs(
                precipitation_1h_mm=weather["precipitation_mm_h"],
                precipitation_24h_mm=weather["precipitation_24h_mm"],
                precipitation_3h_mm=weather["precipitation_3h_mm"],
                precipitation_72h_mm=weather["precipitation_72h_mm"],
                soil_moisture_m3m3=weather["soil_moisture_m3m3"],
            ),
        )
        await session.commit()
    if get_settings().scheduler_enabled:
        # rescore the forecast with the new model, without holding up the response
        asyncio.get_running_loop().create_task(scheduler.forecast_job())
    return RetrainResult(model=ModelInfo(**info), segments_rescored=rescored, log_tail=log_tail)


@router.get("/verifications", response_model=VerificationPage)
async def verification_history(
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    segment_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> VerificationPage:
    """Ground-truth log, newest first."""
    where = "segment_id = :segment_id" if segment_id is not None else "TRUE"
    params = {"limit": limit, "offset": offset, "segment_id": segment_id}
    rows = await session.execute(
        text(
            f"SELECT {VERIFICATION_COLUMNS} FROM ai_field_verifications WHERE {where} "
            "ORDER BY verified_at DESC LIMIT :limit OFFSET :offset"
        ),
        params,
    )
    total = (
        await session.execute(
            text(f"SELECT COUNT(*) FROM ai_field_verifications WHERE {where}"), params
        )
    ).scalar_one()
    return VerificationPage(items=[VerificationOut(**r) for r in rows.mappings()], total=total)


@router.post("/reports/{report_id}/close", response_model=ReportOut)
async def force_close_report(
    report_id: uuid.UUID, session: AsyncSession = Depends(get_session)
) -> ReportOut:
    """Operator override: archive a report immediately, whatever its confidence."""
    row = (
        (
            await session.execute(
                text(
                    "UPDATE flood_reports SET is_active = FALSE, confidence_updated_at = NOW() "
                    f"WHERE report_id = :id RETURNING {REPORT_COLUMNS}"
                ),
                {"id": report_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, detail="Report not found")
    await session.commit()
    return ReportOut(**row)


@router.post("/field-verify", response_model=FieldVerifyOut, status_code=201)
async def field_verify(
    body: FieldVerifyCreate, session: AsyncSession = Depends(get_session)
) -> FieldVerifyOut:
    """Log an on-site check, then settle the linked reports.

    Flooded: linked reports are kept active at full confidence and marked confirmed now,
             as standing water seen by an operator (field_verified_at: it fades over days
             and comes back for a re-check). With none (a road nobody reported), a confirmed
             report is created at the road's midpoint so drivers are warned. The road
             becomes a known flood spot (known_flood_count), flagged like a chronic basin.
    Clear:   linked reports are closed.
    Linked reports are body.report_id if given, otherwise all active reports on the segment.
    The verification is queued for the next ML retraining run (ready_for_training).
    """
    weather = await latest_observation(session)
    raining = bool(weather and weather["is_raining"] and not weather["is_stale"])
    segment = (
        (
            await session.execute(
                text(
                    f"SELECT ({current_risk_sql(raining)})::float AS risk, "
                    "ai_flood_probability::float AS ai FROM road_segments "
                    "WHERE segment_id = :id"
                ),
                {"id": body.segment_id, **FORECAST_PARAMS},
            )
        )
        .mappings()
        .one_or_none()
    )
    if segment is None:
        raise HTTPException(404, detail="Segment not found")

    if body.report_id is not None:
        on_segment = (
            await session.execute(
                text("SELECT segment_id FROM flood_reports WHERE report_id = :id"),
                {"id": body.report_id},
            )
        ).one_or_none()
        if on_segment is None:
            raise HTTPException(404, detail="Report not found")
        if on_segment.segment_id != body.segment_id:
            raise HTTPException(422, detail="Report belongs to a different segment")

    precip_1h = body.precipitation_1h_mm
    if precip_1h is None and weather and not weather["is_stale"]:
        precip_1h = weather["precipitation_mm_h"]

    predicted = body.predicted_risk_score
    if predicted is None:
        # what the model said about this road: its forecast or live score, whichever is higher
        predicted = round(max(segment["risk"], segment["ai"] if raining else 0.0) * 100, 2)

    verification = (
        (
            await session.execute(
                text(
                    f"""
                INSERT INTO ai_field_verifications (segment_id, report_id, predicted_risk_score,
                    precipitation_1h_mm, precipitation_24h_mm, actual_verified_state,
                    admin_notes, verified_by, ready_for_training)
                VALUES (:segment_id, :report_id, :predicted, :p1, :p24, :state, :notes, :by,
                    TRUE)
                RETURNING {VERIFICATION_COLUMNS}
                """
                ),
                {
                    "segment_id": body.segment_id,
                    "report_id": body.report_id,
                    "predicted": predicted,
                    "p1": precip_1h,
                    "p24": body.precipitation_24h_mm,
                    "state": body.actual_verified_state,
                    "notes": body.admin_notes,
                    "by": body.verified_by,
                },
            )
        )
        .mappings()
        .one()
    )

    target = (
        "report_id = :report_id" if body.report_id else "segment_id = :segment_id AND is_active"
    )
    if body.actual_verified_state:
        update = f"""
            UPDATE flood_reports SET is_active = TRUE, confidence_score = 100,
                confirmations_count = confirmations_count + 1,
                last_confirmed_at = NOW(), confidence_updated_at = NOW(),
                field_verified_at = NOW(),
                severity_level = CASE WHEN :set_severity THEN :severity ELSE severity_level END,
                vehicle_clearance_min = CASE WHEN :set_severity THEN :severity
                                             ELSE vehicle_clearance_min END
            WHERE {target} RETURNING report_id
        """
    else:
        update = f"""
            UPDATE flood_reports SET is_active = FALSE, confidence_updated_at = NOW()
            WHERE {target} RETURNING report_id
        """
    ids = list(
        (
            await session.execute(
                text(update),
                {
                    "report_id": body.report_id,
                    "segment_id": body.segment_id,
                    "set_severity": "severity_level" in body.model_fields_set,
                    "severity": body.severity_level,
                },
            )
        )
        .scalars()
        .all()
    )
    if body.actual_verified_state and not ids:
        created = (
            await session.execute(
                text(
                    """
                    INSERT INTO flood_reports (segment_id, geom, severity_level,
                        vehicle_clearance_min, confidence_score, source_type,
                        confirmations_count, last_confirmed_at, confidence_updated_at,
                        field_verified_at)
                    SELECT segment_id, ST_LineInterpolatePoint(geom, 0.5), :severity,
                           :severity, 100, 'ai_prediction', 1, NOW(), NOW(), NOW()
                    FROM road_segments WHERE segment_id = :segment_id
                    RETURNING report_id
                    """
                ),
                {"segment_id": body.segment_id, "severity": body.severity_level},
            )
        ).scalar_one()
        ids.append(created)
    known_spot_id = None
    if body.actual_verified_state:
        await session.execute(
            text(
                "UPDATE road_segments SET known_flood_count = known_flood_count + 1, "
                "known_flood_at = NOW() WHERE segment_id = :id"
            ),
            {"id": body.segment_id},
        )
        known_spot_id = await record_confirmed_spot(
            session, verification["verification_id"], body, ids[0]
        )
    await session.commit()
    return FieldVerifyOut(
        verification=VerificationOut(**verification),
        updated_report_ids=ids if body.actual_verified_state else [],
        closed_report_ids=[] if body.actual_verified_state else ids,
        known_spot_id=known_spot_id,
    )


async def record_confirmed_spot(
    session: AsyncSession, verification_id: uuid.UUID, body: FieldVerifyCreate, report_id
) -> uuid.UUID:
    """Upsert the known flood spot for an operator's "flooded" check (migration 011): at the
    checked report's pin, the road's existing spot, or a new spot. Kept for good, whatever
    happens to the report later."""
    return (
        await session.execute(
            text(
                """
                WITH spot AS (
                    SELECT record_known_flood_spot(
                        :segment_id, r.geom, r.severity_level, TRUE, r.report_id, :notes
                    ) AS spot_id
                    FROM flood_reports r WHERE r.report_id = :report_id
                )
                UPDATE ai_field_verifications v SET known_spot_id = spot.spot_id
                FROM spot WHERE v.verification_id = :vid
                RETURNING v.known_spot_id
                """
            ),
            {
                "segment_id": body.segment_id,
                "report_id": report_id,
                "notes": body.admin_notes,
                "vid": verification_id,
            },
        )
    ).scalar_one()
