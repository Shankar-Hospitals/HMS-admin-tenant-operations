"""HMS-R034: the identity shown next to a patient's name on staff screens. Never for public displays."""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Optional

from app.models.tenant.patient import Patient


def _full_months(start: date, on: date) -> int:
    return (on.year - start.year) * 12 + on.month - start.month - (on.day < start.day)


def estimated_dob(on: date, *, years: Optional[int] = None, months: Optional[int] = None) -> Optional[date]:
    """HMS-R036: the birth date of someone who is exactly this old today; None without an age."""
    if years is None and months is None:
        return None
    total = on.year * 12 + on.month - 1 - (months if months is not None else (years or 0) * 12)
    year, month = divmod(total, 12)
    return date(year, month + 1, min(on.day, monthrange(year, month + 1)[1]))


def age_text(patient: Patient, on: date) -> Optional[str]:
    """In years from two years on, in months or days before. An age given without a birth date is counted on from
    the day it was written down."""
    if patient.dob:
        if patient.dob > on:
            return None
        months = _full_months(patient.dob, on)
        text = f"{months // 12} y" if months >= 24 else f"{months} m" if months else f"{(on - patient.dob).days} d"
        return f"{text} (est.)" if getattr(patient, "dob_estimated", False) else text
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
