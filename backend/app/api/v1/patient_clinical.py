"""A-17: patient allergies, the patient banner, free follow-ups and clinical document settings."""
from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.consultation import Consultation
from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.patient_allergy import PatientAllergy
from app.models.tenant.visit import Visit
from app.schemas.appointment import AppointmentCreate, AppointmentRead
from app.schemas.patient_allergy import (
    AllergyCreate, AllergyInactivate, AllergyRead, AllergyUpdate, ClinicalDocumentSettings, FollowUpBook,
    FollowUpEligibility, PatientBanner, PatientScreenSettings,
    PatientScreenSettingsRead,
)
from app.services import covers, follow_up, hospital_settings, patient_allergies, picture_suggestions, tariff
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit
from app.services.hospital_day import hospital_today
from app.services.doctor_availability_service import first_free_slot

allergies_router = APIRouter()
follow_ups_router = APIRouter()
settings_router = APIRouter()

READ_ROLES = ("nurse", "doctor", "pharmacist", "receptionist", "hospital_admin")
WRITE_ROLES = ("nurse", "doctor", "hospital_admin")


async def _patient(session: AsyncSession, patient_id: uuid.UUID) -> Patient:
    patient = await session.get(Patient, patient_id)
    if patient is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


async def _allergy(session: AsyncSession, allergy_id: uuid.UUID) -> PatientAllergy:
    row = await session.scalar(select(PatientAllergy).where(PatientAllergy.id == allergy_id).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Allergy not found")
    return row


# ── Allergies ────────────────────────────────────────────────────────────────

@allergies_router.get("/patient/{patient_id}", response_model=List[AllergyRead])
async def list_allergies(patient_id: uuid.UUID, include_inactive: bool = False,
                         session: AsyncSession = Depends(get_session),
                         _: dict = Depends(require_role(*READ_ROLES))):
    await _patient(session, patient_id)
    stmt = select(PatientAllergy).where(PatientAllergy.patient_id == patient_id)
    if not include_inactive:
        stmt = stmt.where(PatientAllergy.is_active.is_(True))
    return (await session.scalars(stmt.order_by(PatientAllergy.created_at))).all()


@allergies_router.post("", response_model=AllergyRead, status_code=status.HTTP_201_CREATED)
async def create_allergy(payload: AllergyCreate, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role(*WRITE_ROLES))):
    await _patient(session, payload.patient_id)
    try:
        row = await patient_allergies.add_allergy(
            session, patient_id=payload.patient_id, allergen=payload.allergen, allergy_type=payload.allergy_type,
            reaction=payload.reaction, severity=payload.severity, recorded_by=actor_id(current_user))
    except patient_allergies.DuplicateAllergy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit(session, current_user=current_user, action="CREATE", resource_type="patient_allergy",
                 resource_id=row.id, new_value={"patient_id": str(row.patient_id), "allergy_type": row.allergy_type,
                                                "severity": row.severity})
    await session.commit()
    await session.refresh(row)
    return row


@allergies_router.patch("/{allergy_id}", response_model=AllergyRead)
async def update_allergy(allergy_id: uuid.UUID, payload: AllergyUpdate, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role(*WRITE_ROLES))):
    row = await _allergy(session, allergy_id)
    if not row.is_active:
        raise HTTPException(status_code=409, detail="An inactive allergy cannot be changed")
    old = {"allergy_type": row.allergy_type, "severity": row.severity, "reaction": row.reaction}
    for field, value in payload.model_dump(exclude_unset=True).items():
        if value is not None or field == "reaction":
            setattr(row, field, value)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="patient_allergy",
                 resource_id=row.id, old_value=old,
                 new_value={"allergy_type": row.allergy_type, "severity": row.severity, "reaction": row.reaction})
    await session.commit()
    await session.refresh(row)
    return row


@allergies_router.post("/{allergy_id}/inactivate", response_model=AllergyRead)
async def inactivate_allergy(allergy_id: uuid.UUID, payload: AllergyInactivate,
                             session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role(*WRITE_ROLES))):
    row = await _allergy(session, allergy_id)
    if not row.is_active:
        raise HTTPException(status_code=409, detail="Allergy is already inactive")
    patient_allergies.inactivate(row, user_id=actor_id(current_user), reason=payload.reason)
    record_audit(session, current_user=current_user, action="INACTIVATE", resource_type="patient_allergy",
                 resource_id=row.id, reason=payload.reason)
    await session.commit()
    await session.refresh(row)
    return row


@allergies_router.get("/banner/patient/{patient_id}", response_model=PatientBanner)
async def patient_banner(patient_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                         _: dict = Depends(require_role(*READ_ROLES))):
    await _patient(session, patient_id)
    return await patient_allergies.banner(session, patient_id)


@allergies_router.get("/banner/visit/{visit_id}", response_model=PatientBanner)
async def visit_banner(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                       _: dict = Depends(require_role(*READ_ROLES))):
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    return await patient_allergies.banner(session, visit.patient_id, visit)


# ── Free follow-ups ──────────────────────────────────────────────────────────

@follow_ups_router.get("/eligibility", response_model=FollowUpEligibility)
async def follow_up_eligibility(patient_id: uuid.UUID, doctor_id: uuid.UUID,
                                session: AsyncSession = Depends(get_session),
                                _: dict = Depends(require_role("receptionist", "hospital_admin", "doctor", "nurse"))):
    """Whether checking this patient in with this doctor now would be a free follow-up (read-only preview), or else
    what a check-up package or health card takes off the fee (HMS-R053)."""
    await _patient(session, patient_id)
    doctor = await session.get(Doctor, doctor_id)
    if doctor is None:
        raise HTTPException(status_code=404, detail="Doctor not found")
    found = (await follow_up.evaluate(session, patient_id, doctor)).as_dict()
    if not found["eligible"]:
        today, patient = await hospital_today(session), await session.get(Patient, patient_id)
        fee = await tariff.consultation_fee(session, doctor, rate_plan_id=await tariff.visit_plan_id(session, patient.rate_plan_id),
                                            facility_id=None, on=today)
        cover = await covers.preview(session, patient_id, doctor, fee, today) if fee > 0 else None
        if cover is not None:
            found.update(covered_by=cover.note, to_pay=fee - cover.discount)
    return found


@follow_ups_router.post("/book", response_model=AppointmentRead, status_code=status.HTTP_201_CREATED)
async def book_follow_up(payload: FollowUpBook, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role("doctor", "receptionist", "hospital_admin"))):
    """Book the follow-up appointment the doctor set on the consultation (``follow_up_date``), same doctor."""
    from app.api.v1.appointments import _create_appointment  # local import: appointments imports services we use

    visit = await session.get(Visit, payload.visit_id)
    if visit is None or visit.doctor_id is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    if current_user.get("role") == "doctor":
        doctor = await session.scalar(select(Doctor).where(Doctor.user_id == actor_id(current_user)))
        if doctor is None or doctor.id != visit.doctor_id:
            raise HTTPException(status_code=403, detail="This visit is not assigned to your doctor")
    consultation = await session.scalar(select(Consultation).where(Consultation.visit_id == visit.id))
    if consultation is None or consultation.follow_up_date is None:
        raise HTTPException(status_code=422, detail="Set a follow-up date on the consultation first")

    slot_time = payload.slot_time
    if slot_time is None:
        slot_time = await first_free_slot(session, visit.doctor_id, consultation.follow_up_date,
                                          tenant_schema=current_user.get("tenant_schema"))
        if slot_time is None:
            raise HTTPException(status_code=409, detail="No free slot with this doctor on the follow-up date")
    appointment = AppointmentCreate(patient_id=visit.patient_id, doctor_id=visit.doctor_id, slot_time=slot_time,
                                    channel="desk", appt_type="opd", notes="Follow-up booked from consultation")
    return await _create_appointment(appointment, session, current_user, hold=False)


# ── Clinical document settings ───────────────────────────────────────────────

@settings_router.get("/clinical-documents", response_model=ClinicalDocumentSettings)
async def get_clinical_document_settings(session: AsyncSession = Depends(get_session),
                                         _: dict = Depends(require_role("hospital_admin", "doctor"))):
    return {"show_diagnosis_on_patient_copy": bool(await hospital_settings.get_setting(
        session, hospital_settings.SHOW_DIAGNOSIS_ON_PATIENT_COPY))}


@settings_router.put("/clinical-documents", response_model=ClinicalDocumentSettings)
async def put_clinical_document_settings(payload: ClinicalDocumentSettings,
                                         session: AsyncSession = Depends(get_session),
                                         current_user: dict = Depends(require_role("hospital_admin"))):
    old = await hospital_settings.get_setting(session, hospital_settings.SHOW_DIAGNOSIS_ON_PATIENT_COPY)
    await hospital_settings.set_setting(session, hospital_settings.SHOW_DIAGNOSIS_ON_PATIENT_COPY,
                                        payload.show_diagnosis_on_patient_copy, updated_by=actor_id(current_user))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="hospital_setting",
                 resource_id=hospital_settings.SHOW_DIAGNOSIS_ON_PATIENT_COPY,
                 old_value={"value": old}, new_value={"value": payload.show_diagnosis_on_patient_copy})
    await session.commit()
    return payload


# ── Patient screen in the consulting room (A-58) ─────────────────────────────

@settings_router.get("/patient-screen", response_model=PatientScreenSettingsRead)
async def get_patient_screen_settings(session: AsyncSession = Depends(get_session),
                                      _: dict = Depends(require_role("hospital_admin", "doctor"))):
    return {"enabled": bool(await hospital_settings.get_setting(session, hospital_settings.PATIENT_SCREEN_ENABLED)),
            "suggest_from_notes": picture_suggestions.available()}


@settings_router.put("/patient-screen", response_model=PatientScreenSettingsRead)
async def put_patient_screen_settings(payload: PatientScreenSettings, session: AsyncSession = Depends(get_session),
                                      current_user: dict = Depends(require_role("hospital_admin"))):
    old = await hospital_settings.get_setting(session, hospital_settings.PATIENT_SCREEN_ENABLED)
    await hospital_settings.set_setting(session, hospital_settings.PATIENT_SCREEN_ENABLED, payload.enabled,
                                        updated_by=actor_id(current_user))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="hospital_setting",
                 resource_id=hospital_settings.PATIENT_SCREEN_ENABLED,
                 old_value={"value": old}, new_value={"value": payload.enabled})
    await session.commit()
    return {"enabled": payload.enabled, "suggest_from_notes": picture_suggestions.available()}
