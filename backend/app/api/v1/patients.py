"""
Patients API — UHID registration, search, profile management.

UHID: per-hospital series from the ``uhid_seq`` sequence, e.g. ``SSSH-00001`` (A-21; see
``app.services.patient_identity``). Aadhaar is optional and stored encrypted; responses carry only the last four.
"""
import uuid
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import get_current_user, require_role
from app.db.engine import get_session, tenant_schema_var
from app.services import consent, patient_identity, patient_labels, patient_merge, tariff
from app.services.notifications import TemplateKey, hospital_context, send_notification
from app.services.audit_service import record_audit
from app.models.tenant.consultation import Consultation
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.patient import Patient
from app.models.tenant.prescription import Prescription
from app.models.tenant.visit import Visit
from app.schemas.patient import (
    PatientCreate,
    PatientDuplicateCandidate,
    PatientHistoryConsultation,
    PatientHistoryItem,
    PatientHistoryLabOrder,
    PatientHistoryLabResult,
    PatientRead,
    PatientUpdate,
)

router = APIRouter()

ALLOWED_ROLES = ("receptionist", "hospital_admin", "doctor", "nurse")
STATUS_ROLES = ("receptionist", "hospital_admin")


def _audit_safe(data: dict) -> dict:
    """Patient fields for the audit trail: never the Aadhaar number, only whether it changed."""
    out = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in data.items() if k != "aadhar_number"}
    if "aadhar_number" in data:
        out["aadhaar_last4"] = (data["aadhar_number"] or "")[-4:] or None
    return out


async def _find_duplicate_candidates(
    session: AsyncSession, phone: str, aadhar_number: Optional[str], today: date
) -> List[PatientDuplicateCandidate]:
    """Find active patients that share a phone or Aadhaar number with a new registration."""
    conditions = [Patient.phone == phone]
    aadhaar_condition = patient_identity.aadhaar_matches(aadhar_number) if aadhar_number else None
    if aadhaar_condition is not None:
        conditions.append(aadhaar_condition)

    rows = (await session.execute(
        select(Patient).where(Patient.is_active == True, or_(*conditions))  # noqa: E712
    )).scalars().all()

    candidates = []
    wanted_hash = patient_identity.pii_crypto.lookup_hash(aadhar_number) if aadhar_number else None
    for row in rows:
        matched_on = []
        if row.phone == phone:
            matched_on.append("phone")
        if wanted_hash and row.aadhaar_hash == wanted_hash:
            matched_on.append("aadhar_number")
        candidates.append(
            PatientDuplicateCandidate(
                id=row.id,
                uhid=row.uhid,
                first_name=row.first_name,
                last_name=row.last_name,
                phone=row.phone,
                dob=row.dob,
                patient_age=patient_labels.age_text(row, today),
                patient_gender=row.gender,
                aadhaar_masked=row.aadhaar_masked,
                matched_on=matched_on,
            )
        )
    return candidates


async def _record_patient_audit(
    session: AsyncSession,
    *,
    patient_id: uuid.UUID,
    action: str,
    old_value: Optional[dict],
    new_value: Optional[dict],
    current_user: dict | None,
) -> None:
    record_audit(
        session,
        current_user=current_user,
        action=action,
        resource_type="patient",
        resource_id=patient_id,
        patient_id=patient_id,
        old_value=old_value,
        new_value=new_value,
    )


@router.post("", response_model=PatientRead, status_code=status.HTTP_201_CREATED)
async def register_patient(
    payload: PatientCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*ALLOWED_ROLES)),
):
    return await register(payload, session, current_user)


async def register(payload: PatientCreate, session: AsyncSession, current_user: dict, *, channel: str = "reception") -> Patient:
    """Used by the desk, and by online booking (HMS-R047, channel ``public``)."""
    today = await tariff.tenant_today(session)
    duplicates = await _find_duplicate_candidates(session, payload.phone, payload.aadhar_number, today)
    if duplicates and not payload.override_duplicate:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "A patient with the same phone number or Aadhaar already exists.",
                "duplicates": [c.model_dump(mode="json") for c in duplicates],
            },
        )

    data = payload.model_dump(exclude={"override_duplicate", "aadhar_number", "consent", "age_months"})
    if payload.dob is None:   # HMS-R036: age only
        data["dob"] = patient_labels.estimated_dob(today, years=payload.age, months=payload.age_months)
        data["dob_estimated"] = data["dob"] is not None
        if payload.age_months is not None:
            data["age"] = payload.age_months // 12
    await tariff.require_assignable_plan(session, payload.rate_plan_id)  # A-13

    try:
        uhid = await patient_identity.next_uhid(session)     # A-21: sequence, unique under concurrency
    except patient_identity.UhidFormatError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    patient = Patient(id=uuid.uuid4(), uhid=uhid, **data)
    patient_identity.set_aadhaar(patient, payload.aadhar_number)
    session.add(patient)
    if payload.consent is not None:   # A-48: consent to the current privacy notice, saved with the patient
        await session.flush()
        await consent.record_consent(session, patient_id=patient.id, notice_version=payload.consent.notice_version,
                                     purposes=payload.consent.purposes.model_dump(), channel=channel,
                                     current_user=current_user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="The patient could not be saved; please try again.") from exc
    await session.refresh(patient)

    await _record_patient_audit(
        session,
        patient_id=patient.id,
        action="CREATE",
        old_value=None,
        new_value={
            **_audit_safe({**data, "aadhar_number": payload.aadhar_number}),
            "uhid": patient.uhid,
            "duplicate_override": bool(duplicates and payload.override_duplicate),
        },
        current_user=current_user,
    )
    if patient.phone:
        # Queued in the same transaction as the audit record; the worker sends it.
        hospital_name, _ = await hospital_context(session, tenant_schema_var.get())
        send_notification(session, patient, TemplateKey.PATIENT_WELCOME, {
            "patient_name": patient.first_name,
            "hospital_name": hospital_name,
            "uhid": patient.uhid,
        })
    await session.commit()

    return patient


@router.get("", response_model=List[PatientRead])
async def list_patients(
    q: Optional[str] = Query(None, description="Search by name, phone, or UHID"),
    include_inactive: bool = Query(False, description="Include deactivated patient records"),
    skip: int = 0,
    limit: int = Query(20, le=100),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("operations_manager", *ALLOWED_ROLES)),
):
    stmt = select(Patient)
    if not include_inactive:
        stmt = stmt.where(Patient.is_active == True)  # noqa: E712
    if q:
        term = f"%{q}%"
        conditions = [
            Patient.uhid.ilike(term),
            Patient.phone.ilike(term),
            func.concat(Patient.first_name, " ", Patient.last_name).ilike(term),
            Patient.first_name.ilike(term),
            Patient.last_name.ilike(term),
            Patient.legacy_uhid.ilike(term),                     # A-21: previous system's number
        ]
        # Aadhaar (A-21): the last four digits, or the full 12-digit number via its keyed hash.
        digits = q.strip().replace(" ", "").replace("-", "")
        if digits.isdigit() and len(digits) == 4:
            conditions.append(Patient.aadhaar_last4 == digits)
        elif digits.isdigit() and len(digits) == 12:
            conditions.append(patient_identity.aadhaar_matches(digits))
        stmt = stmt.where(or_(*conditions))
    stmt = stmt.order_by(Patient.created_at.desc()).offset(skip).limit(limit)
    result = await session.execute(stmt)
    patients = list(result.scalars().all())
    if q and skip == 0:
        # A-52: a merged duplicate's UHID (or previous system number) still finds the patient kept.
        term = q.strip()
        merged = (await session.execute(select(Patient).where(
            Patient.merged_into_id.is_not(None),
            or_(func.lower(Patient.uhid) == term.lower(), func.lower(Patient.legacy_uhid) == term.lower()),
        ))).scalars().all()
        seen = {p.id for p in patients}
        for dup in merged:
            kept = await patient_merge.resolve(session, dup)
            if kept.id not in seen and (include_inactive or kept.is_active):
                patients.insert(0, kept)
                seen.add(kept.id)
    return patients


@router.get("/{patient_id}", response_model=PatientRead)
async def get_patient(
    patient_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("operations_manager", *ALLOWED_ROLES)),
):
    patient = await session.get(Patient, patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


@router.patch("/{patient_id}", response_model=PatientRead)
async def update_patient(
    patient_id: uuid.UUID,
    payload: PatientUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*ALLOWED_ROLES)),
):
    patient = await session.get(Patient, patient_id)
    if not patient or not patient.is_active:
        raise HTTPException(status_code=404, detail="Patient not found")
    update_data = payload.model_dump(exclude_unset=True)
    if "aadhar_number" in update_data:                       # A-21: encrypted; audit only the last four
        number = update_data.pop("aadhar_number")
        if (patient.aadhaar_hash or None) != (patient_identity.pii_crypto.lookup_hash(number) if number else None):
            old_last4 = patient.aadhaar_last4
            patient_identity.set_aadhaar(patient, number)
            await _record_patient_audit(
                session, patient_id=patient.id, action="UPDATE", current_user=current_user,
                old_value={"aadhaar_last4": old_last4}, new_value={"aadhaar_last4": patient.aadhaar_last4},
            )
    if update_data.get("rate_plan_id") is not None and update_data["rate_plan_id"] != patient.rate_plan_id:
        await tariff.require_assignable_plan(session, update_data["rate_plan_id"])  # A-13

    # HMS-R036: a birth date written down is exact; a new age moves an estimated (or missing) one.
    if "last_name" in update_data:
        update_data["last_name"] = (update_data["last_name"] or "").strip()
    current_dob = update_data.get("dob", None if patient.dob_estimated else patient.dob)
    if "dob" in update_data:
        update_data["dob_estimated"] = False
    if current_dob is None and update_data.get("age") is not None:
        update_data["dob"] = patient_labels.estimated_dob(await tariff.tenant_today(session), years=update_data["age"])
        update_data["dob_estimated"] = True

    def _serialize(value):
        return value.isoformat() if hasattr(value, "isoformat") else value

    old_value = {}
    new_value = {}
    for field, value in update_data.items():
        current = getattr(patient, field)
        if current == value:
            continue
        old_value[field] = _serialize(current)
        new_value[field] = _serialize(value)
        setattr(patient, field, value)

    if new_value:
        await _record_patient_audit(
            session,
            patient_id=patient.id,
            action="UPDATE",
            old_value=old_value,
            new_value=new_value,
            current_user=current_user,
        )

    await session.commit()
    await session.refresh(patient)
    return patient


@router.post("/{patient_id}/deactivate", response_model=PatientRead)
async def deactivate_patient(
    patient_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*STATUS_ROLES)),
):
    """Mark a patient record inactive (e.g. duplicate/merged record). Reversible."""
    patient = await session.get(Patient, patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    if not patient.is_active:
        return patient

    patient.is_active = False
    await _record_patient_audit(
        session,
        patient_id=patient.id,
        action="UPDATE",
        old_value={"is_active": True},
        new_value={"is_active": False},
        current_user=current_user,
    )
    await session.commit()
    await session.refresh(patient)
    return patient


@router.post("/{patient_id}/reactivate", response_model=PatientRead)
async def reactivate_patient(
    patient_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*STATUS_ROLES)),
):
    """Restore a previously deactivated patient record."""
    patient = await session.get(Patient, patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    if patient.is_active:
        return patient
    if patient.merged_into_id:   # A-52: only an admin's undo brings a merged record back
        raise HTTPException(status_code=409, detail="This record was merged: an admin can undo the merge")

    patient.is_active = True
    await _record_patient_audit(
        session,
        patient_id=patient.id,
        action="UPDATE",
        old_value={"is_active": False},
        new_value={"is_active": True},
        current_user=current_user,
    )
    await session.commit()
    await session.refresh(patient)
    return patient


@router.get("/{patient_id}/history", response_model=List[PatientHistoryItem])
async def get_patient_history(
    patient_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(*ALLOWED_ROLES)),
):
    """Return all visits for a patient enriched with consultation, prescription and lab results."""
    patient = await session.get(Patient, patient_id)
    if not patient or not patient.is_active:
        raise HTTPException(status_code=404, detail="Patient not found")

    visits = (
        await session.execute(
            select(Visit)
            .where(Visit.patient_id == patient_id)
            .order_by(Visit.created_at.desc())
        )
    ).scalars().all()

    items: List[PatientHistoryItem] = []
    for visit in visits:
        doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
        dept = await session.get(Department, visit.department_id) if visit.department_id else None

        consult = (
            await session.execute(
                select(Consultation).where(Consultation.visit_id == visit.id)
            )
        ).scalar_one_or_none()

        rx = (
            await session.execute(
                select(Prescription).where(Prescription.visit_id == visit.id)
            )
        ).scalar_one_or_none()

        lab_orders_rows = (
            await session.execute(
                select(LabOrder).where(LabOrder.visit_id == visit.id)
            )
        ).scalars().all()

        lab_items: List[PatientHistoryLabOrder] = []
        for lo in lab_orders_rows:
            lab_result = (
                await session.execute(
                    select(LabResult)
                    .where(LabResult.lab_order_id == lo.id)
                    .order_by(LabResult.reported_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            lab_items.append(
                PatientHistoryLabOrder(
                    id=lo.id,
                    tests=lo.tests,
                    status=lo.status,
                    result=PatientHistoryLabResult(
                        results=lab_result.results,
                        reported_at=lab_result.reported_at,
                        report_url=lab_result.report_url,
                        corrected_at=lab_result.corrected_at,
                    ) if lab_result else None,
                )
            )

        items.append(
            PatientHistoryItem(
                visit_id=visit.id,
                visit_date=visit.created_at,
                status=visit.status,
                doctor_name=doctor.full_name if doctor else None,
                department_name=dept.name if dept else None,
                consultation=PatientHistoryConsultation(
                    chief_complaint=consult.chief_complaint,
                    examination=consult.examination,
                    diagnosis_icd10=consult.diagnosis_icd10,
                    notes=consult.notes,
                    follow_up_date=consult.follow_up_date,
                ) if consult else None,
                medicines=rx.medicines if rx else None,
                prescription_instructions=rx.instructions if rx else None,
                lab_orders=lab_items,
            )
        )

    return items
