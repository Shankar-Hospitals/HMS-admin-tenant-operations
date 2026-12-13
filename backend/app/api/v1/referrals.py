"""Referrals API (A-18): internal cross-consults with a linked appointment, external referral letters."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.document import DOCUMENT_TYPE_REFERRAL_LETTER
from app.models.tenant.doctor import Doctor
from app.models.tenant.referral import Referral
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.appointment import AppointmentCreate
from app.schemas.referral import ReferralCancel, ReferralCreate, ReferralRead, VisitReferrals
from app.services import referrals
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import first_free_slot
from app.services.document_service import (
    DocumentFinalizationError, DocumentIntegrityError, finalize_document, read_document_bytes,
)
from app.services.notifications import hospital_context
from app.services.prescription_document import prescription_document_storage
from app.services.tariff import tenant_today

router = APIRouter()

READ_ROLES = ("doctor", "nurse", "receptionist", "hospital_admin")


async def _my_doctor(session: AsyncSession, current_user: dict) -> Doctor | None:
    if current_user.get("role") != "doctor":
        return None
    doctor = await session.scalar(select(Doctor).where(Doctor.user_id == actor_id(current_user)))
    if doctor is None:
        raise HTTPException(status_code=403, detail="No doctor profile for this user")
    return doctor


async def _referral(session: AsyncSession, referral_id: uuid.UUID, *, lock: bool = False) -> Referral:
    stmt = select(Referral).where(Referral.id == referral_id)
    referral = await session.scalar(stmt.with_for_update() if lock else stmt)
    if referral is None:
        raise HTTPException(status_code=404, detail="Referral not found")
    return referral


@router.post("", response_model=ReferralRead, status_code=status.HTTP_201_CREATED)
async def create_referral(payload: ReferralCreate, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role("doctor", "hospital_admin"))):
    visit = await session.get(Visit, payload.visit_id)
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    if visit.status == VisitStatus.CANCELLED.value:
        raise HTTPException(status_code=409, detail="The visit is cancelled")
    me = await _my_doctor(session, current_user)
    if me is not None and me.id != visit.doctor_id:
        raise HTTPException(status_code=403, detail="This visit is not assigned to your doctor")

    referral = Referral(
        id=uuid.uuid4(), referral_number=await referrals.next_number(session), visit_id=visit.id,
        patient_id=visit.patient_id, from_doctor_id=visit.doctor_id, kind=payload.kind, reason=payload.reason.strip(),
        clinical_summary=payload.clinical_summary, urgency=payload.urgency, status="REFERRED",
        created_by=actor_id(current_user),
        external_doctor_name=payload.external_doctor_name, external_facility=payload.external_facility,
        external_specialty=payload.external_specialty,
    )

    def audit() -> None:
        record_audit(session, current_user=current_user, action="CREATE", resource_type="referral",
                     resource_id=referral.id, patient_id=visit.patient_id, visit_id=visit.id,
                     new_value={"kind": referral.kind, "to_doctor_id": str(referral.to_doctor_id or ""),
                                "urgency": referral.urgency, "appointment_id": str(referral.appointment_id or "")})

    if payload.kind == "external":
        session.add(referral)
        audit()
        await session.commit()
        await session.refresh(referral)
        return await referrals.enrich(session, referral)

    to_doctor = await session.get(Doctor, payload.to_doctor_id)
    if to_doctor is None or not to_doctor.is_active:
        raise HTTPException(status_code=404, detail="Receiving doctor not found")
    if to_doctor.id == visit.doctor_id:
        raise HTTPException(status_code=422, detail="Refer to another doctor")
    referral.to_doctor_id = to_doctor.id
    referral.to_department_id = to_doctor.department_id
    today = await tenant_today(session)
    slot_time = payload.slot_time
    if slot_time is None:
        day = payload.on_date or today
        if day < today:
            raise HTTPException(status_code=422, detail="A referral is booked for today or later")
        slot_time = await first_free_slot(session, to_doctor.id, day, tenant_schema=current_user.get("tenant_schema"))
        if slot_time is None:
            raise HTTPException(status_code=409, detail=f"Dr. {to_doctor.full_name} has no free slot on {day.isoformat()}")
    elif (slot_time if slot_time.tzinfo else slot_time.replace(tzinfo=timezone.utc)) < datetime.now(timezone.utc):
        raise HTTPException(status_code=422, detail="A referral is booked for today or later")

    session.add(referral)

    async def link(appt) -> None:
        referral.appointment_id = appt.id
        referral.status = "BOOKED"
        audit()

    from app.api.v1.appointments import _create_appointment  # local import: avoids a router import cycle

    await _create_appointment(
        AppointmentCreate(patient_id=visit.patient_id, doctor_id=to_doctor.id, slot_time=slot_time, channel="desk",
                          appt_type="opd", notes=f"Referral {referral.referral_number}"),
        session, current_user, hold=False, before_commit=link)
    await session.refresh(referral)
    return await referrals.enrich(session, referral)


@router.get("/incoming", response_model=List[ReferralRead])
async def incoming_referrals(status_filter: Optional[str] = None, session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role("doctor", "hospital_admin"))):
    """Internal referrals to the calling doctor (all doctors for an admin), newest first."""
    stmt = select(Referral).where(Referral.kind == "internal")
    me = await _my_doctor(session, current_user)
    if me is not None:
        stmt = stmt.where(Referral.to_doctor_id == me.id)
    if status_filter:
        stmt = stmt.where(Referral.status == status_filter.upper())
    rows = (await session.scalars(stmt.order_by(Referral.created_at.desc()).limit(200))).all()
    return [await referrals.enrich(session, r) for r in rows]


@router.get("/visit/{visit_id}", response_model=VisitReferrals)
async def visit_referrals(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                          _: dict = Depends(require_role(*READ_ROLES))):
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    made = (await session.scalars(select(Referral).where(Referral.visit_id == visit.id)
                                  .order_by(Referral.created_at))).all()
    received = (await session.scalar(select(Referral).where(Referral.appointment_id == visit.appointment_id))
                if visit.appointment_id else None)
    return {"made": [await referrals.enrich(session, r) for r in made],
            "received": await referrals.enrich(session, received) if received else None}


@router.post("/{referral_id}/cancel", response_model=ReferralRead)
async def cancel_referral(referral_id: uuid.UUID, payload: ReferralCancel, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role("doctor", "hospital_admin"))):
    referral = await _referral(session, referral_id, lock=True)
    me = await _my_doctor(session, current_user)
    if me is not None and me.id != referral.from_doctor_id:
        raise HTTPException(status_code=403, detail="Only the referring doctor can cancel this referral")
    if referral.status in ("SEEN", "CANCELLED"):
        raise HTTPException(status_code=409, detail=f"Referral is already {referral.status.lower()}")
    referral.status = "CANCELLED"
    referral.cancelled_at = datetime.now(timezone.utc)
    referral.cancelled_by = actor_id(current_user)
    referral.cancel_reason = payload.reason
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="referral",
                 resource_id=referral.id, patient_id=referral.patient_id, reason=payload.reason)
    await session.commit()
    await session.refresh(referral)
    return await referrals.enrich(session, referral)


@router.get("/{referral_id}/letter")
async def referral_letter(referral_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role(*READ_ROLES))):
    """The referral letter PDF (created on first request; a new version only when its content changed)."""
    referral = await _referral(session, referral_id)
    hospital_name, _ = await hospital_context(session, current_user.get("tenant_schema"))
    snapshot = await referrals.letter_snapshot(session, referral, hospital_name)
    try:
        document = await finalize_document(
            session, document_type=DOCUMENT_TYPE_REFERRAL_LETTER, parent_id=referral.id, snapshot=snapshot,
            render_pdf=referrals.build_letter_pdf, storage=prescription_document_storage,
            generated_by_user_id=actor_id(current_user))
        await session.commit()
        pdf = await asyncio.to_thread(read_document_bytes, prescription_document_storage, document)
    except (DocumentFinalizationError, DocumentIntegrityError, OSError) as exc:
        raise HTTPException(status_code=503, detail="The letter could not be generated; try again") from exc
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{referral.referral_number}.pdf"'})
