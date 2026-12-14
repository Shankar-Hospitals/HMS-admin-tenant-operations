"""A-21: per-hospital UHID format and next number (hospital admin)."""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.services import patient_identity
from app.services.audit_service import record_audit

router = APIRouter()


class UhidSettings(BaseModel):
    prefix: str
    separator: str
    digits: int
    next_number: int
    next_uhid: str


class UhidSettingsUpdate(BaseModel):
    prefix: str = Field(min_length=1, max_length=10)
    separator: str = Field(default="-", max_length=1)
    digits: int = Field(default=5, ge=3, le=9)
    # Move the series forward, e.g. to continue after the previous system's last number. Never backwards.
    next_number: Optional[int] = Field(default=None, ge=1)


@router.get("/uhid", response_model=UhidSettings)
async def get_uhid_settings(session: AsyncSession = Depends(get_session),
                            _: dict = Depends(require_role("hospital_admin"))):
    return await patient_identity.settings_view(session)


@router.put("/uhid", response_model=UhidSettings)
async def put_uhid_settings(payload: UhidSettingsUpdate, session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role("hospital_admin"))):
    before = await patient_identity.settings_view(session)
    try:
        await patient_identity.update_settings(
            session, prefix=payload.prefix, separator=payload.separator, digits=payload.digits,
            next_number=payload.next_number, updated_by=uuid.UUID(current_user["sub"]))
    except patient_identity.UhidFormatError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    after = await patient_identity.settings_view(session)
    record_audit(session, current_user=current_user, action="UHID_SETTINGS_UPDATED", resource_type="hospital_setting",
                 resource_id=patient_identity.UHID_FORMAT, old_value=before, new_value=after)
    await session.commit()
    return after
