"""A-48: privacy notice and consent for the website and patient app.

* ``GET /{tenant_slug}/privacy-notice`` — the current notice (no sign-in; rate limited per IP).
* ``GET /{tenant_slug}/me/consents?patient_id=`` and ``POST /{tenant_slug}/me/consents`` — a signed-in patient
  reads and records consent for one of the patient records on their token. Channel ``public``.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.public.v1.deps import current_patient, public_session
from app.schemas.consent import ConsentStatusRead, PrivacyNoticeRead, PublicConsentCapture
from app.services import consent

router = APIRouter(prefix="/{tenant_slug}", tags=["public-privacy"])


def _own_patient(payload: dict, patient_id: uuid.UUID) -> uuid.UUID:
    if str(patient_id) not in {str(p) for p in payload.get("patient_ids", [])}:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient_id


@router.get("/privacy-notice", response_model=PrivacyNoticeRead)
async def public_privacy_notice(session: Annotated[AsyncSession, Depends(public_session)]):
    notice = await consent.current_notice(session)
    if notice is None:
        raise HTTPException(status_code=404, detail="No privacy notice has been published")
    return notice


@router.get("/me/consents", response_model=ConsentStatusRead)
async def my_consents(patient_id: uuid.UUID, payload: Annotated[dict, Depends(current_patient)],
                      session: Annotated[AsyncSession, Depends(public_session)]):
    return await consent.consent_status(session, _own_patient(payload, patient_id))


@router.post("/me/consents", response_model=ConsentStatusRead, status_code=status.HTTP_201_CREATED)
async def give_consent(body: PublicConsentCapture, payload: Annotated[dict, Depends(current_patient)],
                       session: Annotated[AsyncSession, Depends(public_session)]):
    patient_id = _own_patient(payload, body.patient_id)
    await consent.record_consent(session, patient_id=patient_id, notice_version=body.notice_version,
                                 purposes=body.purposes.model_dump(), channel="public",
                                 current_user={"role": "patient", "patient_session": str(payload.get("sub"))})
    await session.commit()
    return await consent.consent_status(session, patient_id)
