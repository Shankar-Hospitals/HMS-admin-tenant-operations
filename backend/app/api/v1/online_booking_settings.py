"""HMS-R047: the hospital admin turns online booking on and sets its rules."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.public.user import Tenant
from app.models.tenant.doctor import Doctor
from app.schemas.online_booking import BookingRules, BookingSettingsRead
from app.services import booking_cache, consent, hospital_settings, prepayments
from app.services.audit_service import record_audit
from app.services.online_booking import SETTING_KEY, load_rules
from app.services.setup_checklist import sms_ready

router = APIRouter()
admin = require_role("hospital_admin")


async def _view(session: AsyncSession, current_user: dict) -> BookingSettingsRead:
    tenant = await session.scalar(select(Tenant).where(Tenant.schema_name == current_user["tenant_schema"]))
    return BookingSettingsRead(**(await load_rules(session)).model_dump(),
                               page_path=f"/book/{tenant.slug}" if tenant and tenant.slug else None,
                               sms_ready=bool(tenant) and await sms_ready(session, tenant.id),
                               notice_ready=await consent.current_notice(session) is not None,
                               payments_ready=await prepayments.possible(session, current_user["tenant_schema"]))


@router.get("/online-booking", response_model=BookingSettingsRead)
async def read_settings(session: AsyncSession = Depends(get_session), current_user: dict = Depends(admin)):
    return await _view(session, current_user)


@router.put("/online-booking", response_model=BookingSettingsRead)
async def save_settings(payload: BookingRules, session: AsyncSession = Depends(get_session), current_user: dict = Depends(admin)):
    hidden = set(payload.hidden_doctor_ids)
    if hidden - set(await session.scalars(select(Doctor.id).where(Doctor.id.in_(hidden)))):
        raise HTTPException(status_code=422, detail="Unknown doctor")
    old, new = (await load_rules(session)).model_dump(mode="json"), payload.model_dump(mode="json")
    await hospital_settings.set_setting(session, SETTING_KEY, new, updated_by=uuid.UUID(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="online_booking", old_value=old, new_value=new)
    await session.commit()
    await booking_cache.drop(booking_cache.doctors_key(current_user["tenant_schema"]))
    return await _view(session, current_user)
