import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.queries import (
    AI_PROBABILITY_HAZARD_FROM,
    UNCONFIRMED_MACHINE_REPORT,
    report_features,
    segment_features,
    segments_needing_verification,
)
from app.routers.reports import REPORT_COLUMNS
from app.schemas import (
    AdminOverview,
    AdminStats,
    FieldVerifyCreate,
    FieldVerifyOut,
    ModelInfo,
    ReportOut,
    RetrainResult,
    VerificationOut,
    VerificationPage,
)
from app.security import require_admin_key
from services import ml_predictor
from services.weather import latest_observation

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin_key)])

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
        needs_verification_segments=needs_verification,
        recent_verifications=[VerificationOut(**r) for r in verifications.mappings()],
        model=ModelInfo(**ml_predictor.get_predictor().info()),
    )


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
                soil_moisture_m3m3=weather["soil_moisture_m3m3"],
            ),
        )
        await session.commit()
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

    Flooded: linked reports are kept active at full confidence and marked confirmed now.
    Clear:   linked reports are closed.
    Linked reports are body.report_id if given, otherwise all active reports on the segment.
    The verification is queued for the next ML retraining run (ready_for_training).
    """
    segment = (
        (
            await session.execute(
                text(
                    "SELECT ai_flood_probability::float AS p FROM road_segments "
                    "WHERE segment_id = :id"
                ),
                {"id": body.segment_id},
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
    if precip_1h is None:
        weather = await latest_observation(session)
        if weather and not weather["is_stale"]:
            precip_1h = weather["precipitation_mm_h"]

    predicted = body.predicted_risk_score
    if predicted is None:
        predicted = round(segment["p"] * 100, 2)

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
                last_confirmed_at = NOW(), confidence_updated_at = NOW()
            WHERE {target} RETURNING report_id
        """
    else:
        update = f"""
            UPDATE flood_reports SET is_active = FALSE, confidence_updated_at = NOW()
            WHERE {target} RETURNING report_id
        """
    ids = (
        (
            await session.execute(
                text(update), {"report_id": body.report_id, "segment_id": body.segment_id}
            )
        )
        .scalars()
        .all()
    )
    await session.commit()
    return FieldVerifyOut(
        verification=VerificationOut(**verification),
        updated_report_ids=ids if body.actual_verified_state else [],
        closed_report_ids=[] if body.actual_verified_state else ids,
    )
