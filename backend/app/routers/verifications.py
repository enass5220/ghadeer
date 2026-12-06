from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import AIFieldVerification
from app.schemas import VerificationCreate, VerificationOut

router = APIRouter(prefix="/verifications", tags=["verifications"])


def _out(v: AIFieldVerification) -> VerificationOut:
    return VerificationOut(
        verification_id=v.verification_id,
        segment_id=v.segment_id,
        predicted_risk_score=v.predicted_risk_score,
        precipitation_1h_mm=v.precipitation_1h_mm,
        precipitation_24h_mm=v.precipitation_24h_mm,
        actual_verified_state=v.actual_verified_state,
        admin_notes=v.admin_notes,
        verified_by=v.verified_by,
        verified_at=v.verified_at,
    )


@router.get("", response_model=list[VerificationOut])
async def list_verifications(
    segment_id: int | None = None,
    limit: int = Query(50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[VerificationOut]:
    stmt = select(AIFieldVerification).order_by(AIFieldVerification.verified_at.desc())
    if segment_id is not None:
        stmt = stmt.where(AIFieldVerification.segment_id == segment_id)
    result = await session.scalars(stmt.limit(limit))
    return [_out(v) for v in result]


@router.post("", response_model=VerificationOut, status_code=201)
async def create_verification(
    body: VerificationCreate, session: AsyncSession = Depends(get_session)
) -> VerificationOut:
    """Log operator ground truth for a segment (training label for the model)."""
    v = AIFieldVerification(**body.model_dump())
    session.add(v)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail="Unknown segment_id") from exc
    await session.refresh(v)
    return _out(v)
