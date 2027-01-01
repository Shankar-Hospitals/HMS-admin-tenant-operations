"""HMS-R049: the page behind the link in a feedback message. No sign-in: the link is for one visit, for two weeks."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.public.v1.deps import enforce_limit, public_session, public_tenant
from app.core.config import settings
from app.core.rate_limit import client_ip
from app.models.public.user import Tenant
from app.models.tenant.doctor import Doctor
from app.models.tenant.visit import Visit
from app.services import feedback
from app.services.appointment_links import AppointmentLinkError

router = APIRouter(prefix="/{tenant_slug}/visit-feedback", tags=["public-feedback"])
TenantDep = Annotated[Tenant, Depends(public_tenant)]
SessionDep = Annotated[AsyncSession, Depends(public_session)]


class Question(BaseModel):
    """What the page shows: nothing about the patient or the reason for the visit."""
    doctor_name: Optional[str]
    day: date
    answered: bool


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: int = Field(ge=1, le=5)
    comments: Optional[str] = Field(None, max_length=1000)


async def _visit(session: AsyncSession, tenant: Tenant, token: str) -> Visit:
    try:
        visit = await session.get(Visit, feedback.visit_of(tenant.schema_name, token))
    except AppointmentLinkError:
        visit = None
    if visit is None:
        raise HTTPException(status_code=404, detail="This link is not valid any more.")
    return visit


@router.get("/{token}", response_model=Question)
async def question(token: str, tenant: TenantDep, session: SessionDep):
    visit = await _visit(session, tenant, token)
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    return Question(doctor_name=doctor.full_name if doctor else None, day=await feedback.visit_day(session, tenant.schema_name, visit),
                    answered=await feedback.answered(session, visit.id))


@router.post("/{token}", status_code=status.HTTP_204_NO_CONTENT)
async def give(token: str, body: Answer, request: Request, tenant: TenantDep, session: SessionDep):
    """Once for a visit: 409 afterwards."""
    await enforce_limit("feedback_ip", f"{tenant.id}:{client_ip(request)}", settings.BOOKING_LIMIT_PER_IP, 3600, fail_open=False)
    visit_id: uuid.UUID = (await _visit(session, tenant, token)).id
    if await feedback.answer(session, visit_id, rating=body.rating, comments=body.comments, channel=feedback.ASKED) is None:
        raise HTTPException(status_code=409, detail="You have answered already. Thank you.")
