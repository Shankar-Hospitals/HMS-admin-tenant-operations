"""A-48: privacy notice (``/privacy-notices``) and patient consent (``/patients/{id}/consents``)."""
import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.patient import Patient
from app.models.tenant.privacy import PrivacyNotice
from app.schemas.consent import (
    ConsentCapture, ConsentStatusRead, ConsentWithdraw, PrivacyNoticeCreate, PrivacyNoticeRead,
)
from app.services import consent

notices_router = APIRouter()
consents_router = APIRouter()

READERS = ("receptionist", "hospital_admin", "doctor", "nurse")
CAPTURERS = ("receptionist", "hospital_admin")


@notices_router.get("/current", response_model=PrivacyNoticeRead)
async def get_current_notice(session: AsyncSession = Depends(get_session), _: dict = Depends(require_role(*READERS))):
    notice = await consent.current_notice(session)
    if notice is None:
        raise HTTPException(status_code=404, detail="No privacy notice has been published")
    return notice


@notices_router.get("", response_model=List[PrivacyNoticeRead])
async def list_notices(session: AsyncSession = Depends(get_session),
                       _: dict = Depends(require_role("hospital_admin"))):
    return (await session.scalars(select(PrivacyNotice).order_by(PrivacyNotice.version.desc()))).all()


@notices_router.post("", response_model=PrivacyNoticeRead, status_code=status.HTTP_201_CREATED)
async def publish_notice(payload: PrivacyNoticeCreate, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role("hospital_admin"))):
    """Publish the next version. Every patient is asked again at their next registration or visit."""
    if bool(payload.local_language) != bool((payload.text_local or "").strip()):
        raise HTTPException(status_code=422, detail="Give both the local language and its text, or neither")
    notice = await consent.publish_notice(session, text_en=payload.text_en.strip(),
                                          local_language=payload.local_language,
                                          text_local=(payload.text_local or "").strip() or None,
                                          current_user=current_user)
    await session.commit()
    return notice


async def _patient(session: AsyncSession, patient_id: uuid.UUID) -> Patient:
    patient = await session.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


@consents_router.get("/{patient_id}/consents", response_model=ConsentStatusRead)
async def get_consents(patient_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                       _: dict = Depends(require_role(*READERS))):
    await _patient(session, patient_id)
    return await consent.consent_status(session, patient_id)


@consents_router.post("/{patient_id}/consents", response_model=ConsentStatusRead, status_code=status.HTTP_201_CREATED)
async def capture_consent(patient_id: uuid.UUID, payload: ConsentCapture,
                          session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role(*CAPTURERS))):
    await _patient(session, patient_id)
    await consent.record_consent(session, patient_id=patient_id, notice_version=payload.notice_version,
                                 purposes=payload.purposes.model_dump(), channel="reception",
                                 current_user=current_user)
    await session.commit()
    return await consent.consent_status(session, patient_id)


@consents_router.post("/{patient_id}/consents/{purpose}/withdraw", response_model=ConsentStatusRead)
async def withdraw_consent(patient_id: uuid.UUID, purpose: str, payload: ConsentWithdraw,
                           session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role(*CAPTURERS))):
    await _patient(session, patient_id)
    await consent.withdraw(session, patient_id=patient_id, purpose=purpose, reason=payload.reason,
                           current_user=current_user)
    await session.commit()
    return await consent.consent_status(session, patient_id)
