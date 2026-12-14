"""Consultation content captured in the prescription PDF snapshot (A-17).

The snapshot is taken when the consultation is completed and again after each controlled amendment (A-47), so the
PDF never changes when the chart is edited outside an amendment. A hospital can hide the diagnosis on the copy sent to the patient (``show_diagnosis_on_patient_copy``).
"""
from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.consultation import Consultation
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.visit import Visit
from app.models.tenant.vitals import Vitals
from app.services import patient_allergies

VITAL_FIELDS = ("temperature", "pulse", "respiratory_rate", "bp_systolic", "bp_diastolic", "spo2", "pain_score",
                "height", "weight", "bmi", "blood_glucose")


def _lab_test_name(test: Any) -> str:
    if isinstance(test, dict):
        return str(test.get("test_name") or test.get("test") or test.get("test_code") or "Lab test")
    return str(test)


async def clinical_sections(session: AsyncSession, visit: Visit) -> dict[str, Any]:
    consultation = await session.scalar(select(Consultation).where(Consultation.visit_id == visit.id))
    vitals = await session.scalar(select(Vitals).where(Vitals.visit_id == visit.id)
                                  .order_by(Vitals.recorded_at.desc()).limit(1))
    orders = (await session.scalars(select(LabOrder).where(LabOrder.visit_id == visit.id)
                                    .order_by(LabOrder.ordered_at))).all()
    allergies = await patient_allergies.active_allergies(session, visit.patient_id)
    lab_tests: list[str] = []
    for order in orders:
        if order.status == "cancelled":
            continue
        lab_tests.extend(_lab_test_name(t) for t in (order.tests or []))
    sections = {
        "chief_complaint": (consultation.chief_complaint if consultation else None)
        or (vitals.chief_complaint if vitals else None),
        "history": consultation.history if consultation else None,
        "examination": consultation.examination if consultation else None,
        "diagnosis": [{"code": d.get("code"), "description": d.get("description")}
                      for d in ((consultation.diagnosis_icd10 if consultation else None) or [])
                      if isinstance(d, dict)],
        "follow_up_date": consultation.follow_up_date.isoformat()
        if consultation and consultation.follow_up_date else None,
        "lab_tests": lab_tests,
        "allergies": patient_allergies.allergy_snapshot(allergies),
        "known_no_allergies": bool(vitals.known_no_allergies) if vitals and not allergies
        and vitals.known_no_allergies is not None else None,
        "vitals": {f: getattr(vitals, f) for f in VITAL_FIELDS if getattr(vitals, f) is not None} if vitals else {},
    }
    # A-47: added only when present, so snapshots (and checksums) of consultations without them are unchanged
    if consultation and consultation.advice:
        sections["advice"] = consultation.advice
    if consultation and consultation.provisional_diagnosis_icd10:
        sections["provisional_diagnosis"] = [{"code": d.get("code"), "description": d.get("description")}
                                             for d in consultation.provisional_diagnosis_icd10 if isinstance(d, dict)]
    return sections


def patient_copy(snapshot: dict) -> dict:
    """The snapshot for the copy sent to the patient when the hospital hides the diagnosis."""
    out = copy.deepcopy(snapshot)
    out["copy"] = "patient"
    clinical = out.get("clinical")
    if isinstance(clinical, dict):
        clinical["diagnosis"] = []
        clinical.pop("provisional_diagnosis", None)
        clinical["diagnosis_hidden"] = True
    return out
