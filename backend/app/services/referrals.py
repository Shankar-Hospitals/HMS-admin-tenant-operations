"""Referrals (A-18).

An internal referral (cross-consult) books an appointment with the receiving doctor, same day or later, in the
same transaction as the referral; the receiving doctor sees it in their incoming list and on the visit created at
check-in. Completing that consultation marks it ``SEEN``. An external referral produces a letter PDF, stored like
other clinical documents (write-once, versioned).
"""
from __future__ import annotations

import io
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.prescription_pdf_service import registration_line
from app.models.tenant.appointment import Appointment
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.referral import Referral
from app.models.tenant.visit import Visit


async def next_number(session: AsyncSession) -> str:
    value = await session.scalar(text("SELECT nextval('referral_number_seq')"))
    return f"REF-{int(value):06d}"


async def enrich(session: AsyncSession, referral: Referral) -> dict[str, Any]:
    from app.schemas.referral import ReferralRead

    data = ReferralRead.model_validate(referral).model_dump()
    patient = await session.get(Patient, referral.patient_id)
    if patient:
        data["patient_name"] = f"{patient.first_name} {patient.last_name}".strip()
        data["patient_uhid"] = patient.uhid
    for key, doctor_id in (("from_doctor_name", referral.from_doctor_id), ("to_doctor_name", referral.to_doctor_id)):
        doctor = await session.get(Doctor, doctor_id) if doctor_id else None
        data[key] = doctor.full_name if doctor else None
    if referral.appointment_id:
        appt = await session.get(Appointment, referral.appointment_id)
        data["slot_time"] = appt.slot_time if appt else None
    return data


async def mark_seen(session: AsyncSession, visit: Visit, now: datetime | None = None) -> Referral | None:
    """Called when a consultation is completed: the referral that booked this visit's appointment is seen."""
    if visit.appointment_id is None:
        return None
    referral = await session.scalar(select(Referral).where(Referral.appointment_id == visit.appointment_id,
                                                           Referral.status == "BOOKED").with_for_update())
    if referral is not None:
        referral.status = "SEEN"
        referral.seen_at = now or datetime.now(timezone.utc)
    return referral


def _age(dob: date | None, on: date) -> str | None:
    if dob is None:
        return None
    return str(on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day)))


async def letter_snapshot(session: AsyncSession, referral: Referral, hospital_name: str | None) -> dict[str, Any]:
    """Everything the letter shows, captured once per version (no phone numbers or Aadhaar)."""
    from app.services.prescription_clinical import clinical_sections

    visit = await session.get(Visit, referral.visit_id)
    patient = await session.get(Patient, referral.patient_id)
    from_doctor = await session.get(Doctor, referral.from_doctor_id) if referral.from_doctor_id else None
    to_doctor = await session.get(Doctor, referral.to_doctor_id) if referral.to_doctor_id else None
    department = await session.get(Department, referral.to_department_id) if referral.to_department_id else None
    clinical = await clinical_sections(session, visit) if visit else {}
    created = referral.created_at or datetime.now(timezone.utc)
    return {
        "referral": {"id": str(referral.id), "number": referral.referral_number, "kind": referral.kind,
                     "urgency": referral.urgency, "reason": referral.reason,
                     "clinical_summary": referral.clinical_summary,
                     "date": created.astimezone(timezone.utc).date().isoformat()},
        "hospital": hospital_name,
        "patient": {"name": f"{patient.first_name} {patient.last_name}".strip() if patient else None,
                    "uhid": patient.uhid if patient else None, "gender": patient.gender if patient else None,
                    "age": _age(patient.dob, created.date()) if patient else None},
        "from_doctor": {"name": from_doctor.full_name if from_doctor else None,
                        "specialization": from_doctor.specialization if from_doctor else None,
                        "qualification": from_doctor.qualification if from_doctor else None,
                        # A-46: only when recorded, so letters for doctors without a number keep their content
                        # (and their document version).
                        **({"registration_number": from_doctor.registration_number,
                            "registration_council": from_doctor.registration_council}
                           if from_doctor and from_doctor.registration_number else {})},
        "to": {"doctor": to_doctor.full_name if to_doctor else referral.external_doctor_name,
               "department": department.name if department else None,
               "facility": referral.external_facility, "specialty": referral.external_specialty
               or (to_doctor.specialization if to_doctor else None)},
        "clinical": {k: clinical.get(k) for k in ("diagnosis", "allergies", "vitals", "chief_complaint",
                                                  "examination", "lab_tests")},
    }


def build_letter_pdf(snapshot: dict) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    from app.core.prescription_pdf_service import _fmt_vitals

    styles = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                            bottomMargin=16 * mm)
    ref, patient, to, frm, clinical = (snapshot["referral"], snapshot["patient"], snapshot["to"],
                                       snapshot["from_doctor"], snapshot.get("clinical") or {})
    story: list = []

    def para(label: str | None, value: Any, style: str = "Normal") -> None:
        if value in (None, "", []):
            return
        body = escape(str(value))
        story.append(Paragraph(f"<b>{escape(label)}:</b> {body}" if label else body, styles[style]))

    if snapshot.get("hospital"):
        para(None, snapshot["hospital"], "Heading2")
    story.append(Paragraph("Referral letter" + (" — URGENT" if ref["urgency"] == "urgent" else ""), styles["Title"]))
    para("Referral no.", ref["number"])
    para("Date", ref["date"])
    story.append(Spacer(1, 8))
    recipient = ", ".join(p for p in (to.get("doctor") and f"Dr. {to['doctor']}", to.get("specialty"),
                                       to.get("department"), to.get("facility")) if p)
    para("To", recipient)
    para("Patient", ", ".join(p for p in (patient.get("name"), patient.get("uhid") and f"UHID {patient['uhid']}",
                                          patient.get("age") and f"{patient['age']} years",
                                          patient.get("gender")) if p))
    story.append(Spacer(1, 8))
    para("Reason for referral", ref["reason"])
    para("Clinical summary", ref.get("clinical_summary"))
    para("Chief complaint", clinical.get("chief_complaint"))
    para("Examination", clinical.get("examination"))
    para("Diagnosis", "; ".join(" ".join(p for p in (d.get("code"), d.get("description")) if p)
                                for d in clinical.get("diagnosis") or []))
    para("Vitals", _fmt_vitals(clinical.get("vitals") or {}))
    para("Allergies", "; ".join(a["allergen"] for a in clinical.get("allergies") or []))
    para("Lab tests ordered", ", ".join(clinical.get("lab_tests") or []))
    story.append(Spacer(1, 18))
    para("Referred by", ", ".join(p for p in (frm.get("name") and f"Dr. {frm['name']}", frm.get("qualification"),
                                              frm.get("specialization")) if p))
    para(None, registration_line(frm.get("registration_number"), frm.get("registration_council")) or "")  # A-46
    doc.build(story)
    return buf.getvalue()
