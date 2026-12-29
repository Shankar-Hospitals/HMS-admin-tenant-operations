"""HMS-R034: the identity shown next to a patient's name on staff screens. Never for public displays."""
from __future__ import annotations

from datetime import date
from typing import Optional

from app.models.tenant.patient import Patient


def _full_months(start: date, on: date) -> int:
    return (on.year - start.year) * 12 + on.month - start.month - (on.day < start.day)


def age_text(patient: Patient, on: date) -> Optional[str]:
    """In years from two years on, in months or days before. An age given without a birth date is counted on from
    the day it was written down."""
    if patient.dob:
        if patient.dob > on:
            return None
        months = _full_months(patient.dob, on)
        if months >= 24:
            return f"{months // 12} y"
        return f"{months} m" if months else f"{(on - patient.dob).days} d"
    if patient.age is None:
        return None
    passed = max(_full_months(patient.created_at.date(), on), 0) // 12 if patient.created_at else 0
    return f"{patient.age + passed} y"


def identity(patient: Optional[Patient], on: date) -> dict:
    """The fields of ``schemas.patient_identity.PatientIdentity``."""
    if patient is None:
        return {}
    return {"uhid": patient.uhid, "patient_age": age_text(patient, on), "patient_gender": patient.gender}


def add_identity(item, patient: Optional[Patient], on: date):
    for field, value in identity(patient, on).items():
        setattr(item, field, value)
    return item
