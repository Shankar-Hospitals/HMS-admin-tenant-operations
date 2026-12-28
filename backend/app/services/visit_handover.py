"""HMS-R003: a recorded hand-over is the only way a visit moves to another doctor once it is in the doctor's queue.

Decision 28 Dec (BD-01): it is for a doctor who is on leave or unavailable for long, not for asking a colleague to
review the patient, where the first doctor keeps the visit. A colleague of the same department takes the visit over,
or a hospital admin assigns it. The visit and its token move together. The bill is not changed: the patient has been
billed for the booked doctor, and billing staff decide on any difference.
"""
from __future__ import annotations

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.prescription import Prescription
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.services.audit_service import record_audit
from app.services.clinical_visit_access import linked_doctor

HANDOVER_STATUSES = (VisitStatus.WAITING_FOR_DOCTOR.value, VisitStatus.IN_CONSULTATION.value)


async def visits_to_cover(session: AsyncSession, doctor: Doctor, facility_id: uuid.UUID) -> list[dict]:
    if doctor.department_id is None:
        return []
    rows = (await session.execute(
        select(Visit, Patient, Doctor.full_name, QueueToken.token_no)
        .join(Patient, Patient.id == Visit.patient_id)
        .outerjoin(Doctor, Doctor.id == Visit.doctor_id)
        .outerjoin(QueueToken, QueueToken.visit_id == Visit.id)
        .where(Visit.facility_id == facility_id, Visit.department_id == doctor.department_id,
               Visit.status.in_(HANDOVER_STATUSES), Visit.doctor_id.is_distinct_from(doctor.id))
        .order_by(Visit.created_at.desc())
        .limit(100)
    )).all()
    return [{"id": visit.id, "status": visit.status, "patient_name": f"{patient.first_name} {patient.last_name}".strip(),
             "uhid": patient.uhid, "doctor_name": doctor_name, "token_no": token_no}
            for visit, patient, doctor_name, token_no in rows]


async def hand_over(session: AsyncSession, *, visit_id: uuid.UUID, to_doctor_id: uuid.UUID | None, reason: str,
                    note: str | None, current_user: dict, facility_id: uuid.UUID) -> Visit:
    visit = await session.scalar(select(Visit).where(Visit.id == visit_id, Visit.facility_id == facility_id)
                                 .with_for_update())
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")

    if current_user.get("role") == "doctor":
        me = await linked_doctor(session, current_user)
        if to_doctor_id not in (None, me.id):
            raise HTTPException(status_code=403, detail="A doctor can only take a patient over personally")
        to_doctor_id = me.id
    if to_doctor_id is None:
        raise HTTPException(status_code=422, detail="Choose the doctor who takes the patient")
    if visit.status not in HANDOVER_STATUSES:
        raise HTTPException(status_code=409, detail="Only a patient waiting for the doctor or in consultation can be handed over")
    if visit.doctor_id == to_doctor_id:
        raise HTTPException(status_code=409, detail="The patient is already assigned to this doctor")
    target = await session.get(Doctor, to_doctor_id)
    if target is None or not target.is_active:
        raise HTTPException(status_code=422, detail="Choose an active doctor")
    if target.department_id != visit.department_id:
        raise HTTPException(status_code=409, detail="The doctor must belong to the patient's department")

    previous = visit.doctor_id
    visit.doctor_id = target.id
    for token in (await session.scalars(select(QueueToken).where(QueueToken.visit_id == visit.id))).all():
        token.doctor_id = target.id
    # The prescription prints the doctor who finishes the visit; versions and audit keep who wrote what.
    for prescription in (await session.scalars(select(Prescription).where(Prescription.visit_id == visit.id))).all():
        prescription.doctor_id = target.id
    record_audit(session, current_user=current_user, action="HAND_OVER", resource_type="visit", resource_id=visit.id,
                 patient_id=visit.patient_id, visit_id=visit.id,
                 old_value={"doctor_id": str(previous) if previous else None}, new_value={"doctor_id": str(target.id), "note": (note or "").strip() or None},
                 reason=reason)
    await session.flush()
    return visit
