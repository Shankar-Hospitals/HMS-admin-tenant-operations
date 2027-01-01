"""Visit-linked patient feedback."""

import uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import require_role
from app.core.roles import acts_as
from app.db.engine import get_session
from app.models.public.user import Tenant
from app.models.tenant.feedback import Feedback
from app.models.tenant.visit import Visit
from app.schemas.feedback import FeedbackCreate, FeedbackRead, FeedbackResult, FeedbackSettings, FeedbackSettingsRead
from app.services import feedback as feedback_service, hospital_settings
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import tenant_timezone

router = APIRouter()
_STAFF_ROLES = ("receptionist", "nurse", "doctor", "hospital_admin", "super_admin")


@router.post("", response_model=FeedbackRead, status_code=status.HTTP_201_CREATED)
async def submit_feedback(
    payload: FeedbackCreate,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(*_STAFF_ROLES)),
):
    if not await session.get(Visit, payload.visit_id):
        raise HTTPException(status_code=404, detail="Visit not found")
    # HMS-R049: a visit whose patient was asked by message has a row already, without an answer.
    given = await feedback_service.answer(session, payload.visit_id, rating=payload.rating, comments=payload.comments, channel=payload.channel)
    if given is None:
        raise HTTPException(status_code=409, detail="Feedback already submitted for this visit")
    await session.refresh(given)
    return given


@router.get("/visit/{visit_id}", response_model=FeedbackRead)
async def get_visit_feedback(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "nurse", "doctor", "hospital_admin", "super_admin")),
):
    feedback = (await session.execute(
        select(Feedback).where(Feedback.visit_id == visit_id, Feedback.submitted_at.is_not(None))
    )).scalar_one_or_none()
    if not feedback:
        raise HTTPException(status_code=404, detail="Feedback not found for this visit")
    return feedback


@router.get("", response_model=List[FeedbackResult])
async def list_feedback(
    date_from: Optional[date] = Query(None, description="Day of the answer, in the hospital's time"),
    date_to: Optional[date] = None,
    doctor_id: Optional[uuid.UUID] = None,
    limit: int = Query(1000, ge=1, le=1000),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("operations_manager", "hospital_admin", "super_admin")),
):
    """Answers, newest first. ``uhid`` is for the hospital admin only."""
    schema = current_user["tenant_schema"]
    _, tz = await tenant_timezone(session, schema)

    def start_of(day: date | None) -> datetime | None:
        return datetime.combine(day, time.min, tz).astimezone(timezone.utc) if day else None
    rows = await feedback_service.results(session, start_of(date_from), start_of(date_to + timedelta(days=1)) if date_to else None, doctor_id, limit)
    named = acts_as(current_user, "hospital_admin")
    return [FeedbackResult(
        **FeedbackRead.model_validate(given).model_dump(), doctor_name=doctor, visit_day=(visit.registered_at or visit.created_at).astimezone(tz).date(),
        uhid=visit.uhid if named else None) for given, visit, doctor in rows]


async def _settings(session: AsyncSession, schema: str) -> FeedbackSettingsRead:
    slug = await session.scalar(select(Tenant.slug).where(Tenant.schema_name == schema))
    return FeedbackSettingsRead(enabled=bool(await hospital_settings.get_setting(session, hospital_settings.FEEDBACK_REQUESTS)),
                                link_ready=bool(slug and (settings.PUBLIC_BASE_URL or "").strip()))


@router.get("/settings", response_model=FeedbackSettingsRead)
async def read_settings(session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("hospital_admin"))):
    return await _settings(session, current_user["tenant_schema"])


@router.put("/settings", response_model=FeedbackSettingsRead)
async def save_settings(payload: FeedbackSettings, session: AsyncSession = Depends(get_session),
                        current_user: dict = Depends(require_role("hospital_admin"))):
    """Whether patients are asked by message how the visit was."""
    old = bool(await hospital_settings.get_setting(session, hospital_settings.FEEDBACK_REQUESTS))
    await hospital_settings.set_setting(session, hospital_settings.FEEDBACK_REQUESTS, payload.enabled, updated_by=uuid.UUID(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="feedback_requests",
                 old_value={"enabled": old}, new_value={"enabled": payload.enabled})
    await session.commit()
    return await _settings(session, current_user["tenant_schema"])
