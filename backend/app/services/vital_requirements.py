"""Which pre-vitals each department needs (HMS-R037).

A hospital keeps rules in its settings (key ``vital_requirements``). A rule is for one department or for all of them,
with or without an age range, and gives each vital a level: ``required``, ``optional`` or ``hidden``. The closest rule
applies: the department's rule for the age, the department's general rule, the hospital's rule for the age, the
hospital's general rule. Without any, or for a vital that a rule does not name, the vital is required, as before.

A required measurement may be missing only with a reason ("not taken"). Allergies are always asked and are no part of
the rules.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.department import Department
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit
from app.services import hospital_settings, tariff

SETTING_KEY = "vital_requirements"
LEVELS = ("required", "optional", "hidden")

# vital -> (label, the fields it fills)
MEASUREMENTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "blood_pressure": ("Blood pressure", ("bp_systolic", "bp_diastolic")),
    "temperature": ("Temperature", ("temperature",)),
    "spo2": ("SpO2", ("spo2",)),
    "pulse": ("Pulse", ("pulse",)),
    "respiratory_rate": ("Respiratory rate", ("respiratory_rate",)),
    "weight": ("Weight", ("weight",)),
    "height": ("Height", ("height",)),
    "blood_glucose": ("Blood glucose", ("blood_glucose",)),
    "pain_score": ("Pain score", ("pain_score",)),
}
OBSERVATIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "chief_complaint": ("Chief complaint", ("chief_complaint",)),
    "general_condition": ("General condition", ("general_condition",)),
    "level_of_consciousness": ("Level of consciousness", ("level_of_consciousness",)),
    "nurse_notes": ("Nurse notes", ("nurse_notes",)),
}
VITALS = {**MEASUREMENTS, **OBSERVATIONS}


class RuleError(ValueError):
    """The rules cannot be used (unknown department, two rules for the same patients)."""


def _span(rule: dict) -> tuple[float, float]:
    low, high = rule.get("age_from"), rule.get("age_to")
    return (0 if low is None else low, float("inf") if high is None else high)


def _general(rule: dict) -> bool:
    return rule.get("age_from") is None and rule.get("age_to") is None


async def validate(session: AsyncSession, rules: list[dict]) -> None:
    known = set((await session.scalars(select(Department.id))).all())
    for i, rule in enumerate(rules):
        if rule["department_id"] is not None and uuid.UUID(rule["department_id"]) not in known:
            raise RuleError(f"Rule {i + 1}: the department does not exist")
        low, high = _span(rule)
        if low >= high:
            raise RuleError(f"Rule {i + 1}: the lower age must be below the upper age")
        for other in rules[:i]:
            if other["department_id"] != rule["department_id"] or _general(other) != _general(rule):
                continue
            start, end = _span(other)
            if low < end and start < high:
                raise RuleError(f"Rule {i + 1} is for the same department and ages as an earlier rule")


async def get_rules(session: AsyncSession) -> list[dict]:
    return await hospital_settings.get_setting(session, SETTING_KEY) or []


def _years(patient: Optional[Patient], on: date) -> Optional[int]:
    if patient is None:
        return None
    if patient.dob is None:
        return patient.age
    return on.year - patient.dob.year - ((on.month, on.day) < (patient.dob.month, patient.dob.day))


def levels(rules: list[dict], department_id: Optional[uuid.UUID], age: Optional[int]) -> dict[str, str]:
    """The level of each vital for a patient of this age (years, None when unknown) in this department."""
    def fits(rule: dict) -> bool:
        if rule["department_id"] not in (None, str(department_id) if department_id else None):
            return False
        low, high = _span(rule)
        return _general(rule) or (age is not None and low <= age < high)

    chosen = max((rule for rule in rules if fits(rule)), default=None,
                 key=lambda rule: (rule["department_id"] is not None, not _general(rule)))
    named = (chosen or {}).get("levels") or {}
    return {vital: named.get(vital, "required") for vital in VITALS}


async def levels_for_visit(session: AsyncSession, visit: Visit, patient: Optional[Patient]) -> dict[str, str]:
    rules = await get_rules(session)
    age = _years(patient, await tariff.tenant_today(session)) if rules else None
    return levels(rules, visit.department_id, age)


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def reasons_to_keep(payload: Any) -> Optional[dict[str, str]]:
    """The "not taken" reasons, without those of vitals that were taken after all."""
    kept = {vital: reason for vital, reason in (payload.not_taken or {}).items()
            if any(_empty(getattr(payload, field)) for field in MEASUREMENTS[vital][1])}
    return kept or None


def missing(payload: Any, needed: dict[str, str]) -> list[str]:
    """Labels of the required vitals that have neither a value nor a reason."""
    reasons = payload.not_taken or {}
    return [label for vital, (label, fields) in VITALS.items()
            if needed[vital] == "required" and vital not in reasons
            and any(_empty(getattr(payload, field)) for field in fields)]
