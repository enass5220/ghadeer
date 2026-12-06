from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.queries import AI_PROBABILITY_HAZARD_FROM, report_features, segment_features
from app.schemas import AdminOverview, FieldVerifyCreate, FieldVerifyOut, VerificationOut
from app.security import require_admin_key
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
    return AdminOverview(
        weather=weather,
        is_raining=bool(weather and weather["is_raining"] and not weather["is_stale"]),
        active_reports=await report_features(session),
        traffic_anomalies=await report_features(session, "source_type = 'traffic_anomaly'"),
        high_probability_segments=await segment_features(
            session, "ai_flood_probability >= :ai_cut", {"ai_cut": AI_PROBABILITY_HAZARD_FROM}
        ),
        recent_verifications=[VerificationOut(**r) for r in verifications.mappings()],
    )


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
