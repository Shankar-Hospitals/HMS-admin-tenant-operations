"""HMS-R017: critical lab results. Values are checked on the server, confirmed by the lab, and seen by a doctor.

* The hospital sets critical limits per test, by sex and age if needed. None are built in: a test without limits is
  only compared with its reference range (abnormal, never critical), and the lab can mark any result critical.
* A critical result is verified only after the lab confirms it. That opens an alert for the visit's doctor, stored
  until acknowledged, so a doctor who is offline sees it at the next sign-in.
* Not acknowledged in time (``escalation_minutes``), or without an assigned doctor, the alert is also shown to the
  other doctors of the department and the hospital admin, who may acknowledge it with a note.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, false, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.models.public.user import User
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_critical_alert import LabCriticalAlert
from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.lab_test_master import LabTestMaster
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit
from app.services import hospital_settings, tariff
from app.services.audit_service import record_audit

SETTINGS_KEY = "lab_critical_alerts"
DEFAULT_SETTINGS = {"enabled": True, "escalation_minutes": 30}
CONFIRMATION_REQUIRED = "CRITICAL_CONFIRMATION_REQUIRED"

_NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?|[+-]?\.\d+"
_VALUE = re.compile(rf"^\s*(<=|>=|<|>|≤|≥)?\s*({_NUMBER})\s*(\D*?)\s*$")
_RANGE = re.compile(rf"^\s*({_NUMBER})\s*(?:-|–|—|to)\s*({_NUMBER})\s*\D*$", re.IGNORECASE)
_ONE_SIDED = re.compile(rf"^\s*(<=|>=|<|>|≤|≥)\s*({_NUMBER})\s*\D*$")


# ── Checking values ──────────────────────────────────────────────────────────

def _float(text: str) -> float:
    return float(text.replace(",", ""))


def parse_value(raw: Any, unit: str | None = None) -> tuple[float, str] | None:
    """(number, "<", ">" or "") for a numeric result, or None for text and for a number in another unit."""
    match = _VALUE.match(str(raw)) if raw is not None else None
    if match is None:
        return None
    sign, number, written_unit = match.groups()
    if written_unit and written_unit.casefold() != (unit or "").strip().casefold():
        return None
    return _float(number), {"≤": "<", "<=": "<", "≥": ">", ">=": ">"}.get(sign, sign or "")


def parse_range(text: str | None) -> tuple[float | None, float | None] | None:
    """(low, high) of a plain reference range such as ``12-16`` or ``< 5``; None when it says anything else."""
    if not text:
        return None
    if match := _RANGE.match(text):
        low, high = _float(match[1]), _float(match[2])
        return (low, high) if low <= high else None
    if match := _ONE_SIDED.match(text):
        return (None, _float(match[2])) if match[1] in ("<", "<=", "≤") else (_float(match[2]), None)
    return None


def _beyond(value: tuple[float, str], low: float | None, high: float | None) -> tuple[str, float] | None:
    """("low" | "high", the limit) when the value is outside. "<5" counts as below 5, ">500" as above 500."""
    number, sign = value
    if low is not None and (number < low or (sign == "<" and number <= low)):
        return "low", low
    if high is not None and (number > high or (sign == ">" and number >= high)):
        return "high", high
    return None


def _age_span(patient: Patient | None, on: date) -> tuple[float, float]:
    """The youngest and oldest the patient can be, in years. Unknown age: anything."""
    if patient is not None and patient.dob is not None:
        years = max((on - patient.dob).days, 0) / 365.25
        return years, years
    if patient is not None and patient.age is not None:   # whole years, as written down at registration
        since = max((on - patient.created_at.date()).days, 0) / 365.25 if patient.created_at else 0.0
        return float(patient.age), patient.age + 1 + since
    return 0.0, 200.0


def bands_for(limits: list[dict] | None, patient: Patient | None, on: date) -> list[dict]:
    """The limits that may apply. With sex or age unknown, all that cannot be ruled out: the check errs on alerting."""
    youngest, oldest = _age_span(patient, on)
    sex = (patient.gender or "").lower() if patient is not None else ""
    return [
        band for band in limits or []
        if not (band.get("sex") and sex in ("male", "female") and band["sex"] != sex)
        and not (band.get("age_from") is not None and oldest < band["age_from"])
        and not (band.get("age_to") is not None and youngest >= band["age_to"])
    ]


def check(raw: Any, test: dict, limits: list[dict] | None, patient: Patient | None, on: date) -> dict | None:
    """The flag for one result, or None when it is normal or there is nothing to compare it with."""
    bands = bands_for(limits, patient, on)
    value = parse_value(raw, test.get("unit"))
    if value is None:
        return {"level": "unchecked", "direction": None, "limit": None, "source": "limits"} if bands else None
    for band in bands:
        if hit := _beyond(value, band.get("low"), band.get("high")):
            return {"level": "critical", "direction": hit[0], "limit": hit[1], "source": "limits"}
    reference = parse_range(test.get("reference_range"))
    if reference and (hit := _beyond(value, *reference)):
        return {"level": "abnormal", "direction": hit[0], "limit": hit[1], "source": "range"}
    return None


def result_key(test: dict) -> str | None:
    return test.get("test_code") or test.get("test") or test.get("test_name")


async def assess(session: AsyncSession, order: LabOrder, results: dict | None, marked: dict | None,
                 patient: Patient | None) -> dict[str, dict]:
    """Flags for an order's results, by result key. ``marked`` is what the lab marked critical by hand."""
    tests = {key: test for test in order.tests or [] if isinstance(test, dict) and (key := result_key(test))}
    ids = {uuid.UUID(str(test["test_id"])) for test in tests.values() if test.get("test_id")}
    limits = {str(row.id): row.critical_limits for row in (await session.execute(
        select(LabTestMaster.id, LabTestMaster.critical_limits).where(LabTestMaster.id.in_(ids)))).all()} if ids else {}
    on = await tariff.tenant_today(session)
    flags = {}
    for key, test in tests.items():
        if flag := check((results or {}).get(key), test, limits.get(str(test.get("test_id"))), patient, on):
            flags[key] = flag
    for key, critical in (marked or {}).items():
        if critical and flags.get(key, {}).get("level") != "critical":
            flags[key] = {"level": "critical", "direction": None, "limit": None, "source": "staff"}
    return flags


def store_flags(result: LabResult, flags: dict[str, dict]) -> None:
    result.flags = flags
    result.critical_flags = {key: True for key, flag in flags.items() if flag["level"] == "critical"}


def critical_values(order: LabOrder, result: LabResult) -> list[dict]:
    tests = {result_key(test): test for test in order.tests or [] if isinstance(test, dict)}
    return [
        {"key": key, "test_name": tests.get(key, {}).get("test_name") or key, "value": (result.results or {}).get(key),
         "unit": tests.get(key, {}).get("unit"), "direction": flag["direction"], "limit": flag["limit"],
         "source": flag["source"]}
        for key, flag in (result.flags or {}).items() if flag["level"] == "critical"
    ]


# ── Settings ─────────────────────────────────────────────────────────────────

async def get_settings(session: AsyncSession) -> dict[str, Any]:
    return {**DEFAULT_SETTINGS, **(await hospital_settings.get_setting(session, SETTINGS_KEY) or {})}


# ── Alerts ───────────────────────────────────────────────────────────────────

def _require_confirmed(values: list[dict], confirmed: bool) -> None:
    if not confirmed:
        raise HTTPException(status_code=409, detail={
            "code": CONFIRMATION_REQUIRED, "critical": values,
            "message": "These results are critical. Check them and confirm before verifying."})


async def confirm_before_verification(session: AsyncSession, order: LabOrder, result: LabResult, patient: Patient | None,
                                      *, confirmed: bool, current_user: dict) -> bool:
    """Check the (locked) order's results again and open an alert if needed. Returns whether one was opened.

    Raises 409 when a value is critical and the lab has not confirmed it.
    """
    marked = result.critical_flags if result.flags is None else {
        key: True for key, flag in result.flags.items() if flag["source"] == "staff"}
    store_flags(result, await assess(session, order, result.results, marked, patient))
    values = critical_values(order, result)
    if not values or not (await get_settings(session))["enabled"]:
        return False
    _require_confirmed(values, confirmed)
    alert = LabCriticalAlert(id=uuid.uuid4(), lab_order_id=order.id, visit_id=order.visit_id, values=values,
                             created_at=datetime.now(timezone.utc),
                             confirmed_by_user_id=uuid.UUID(str(current_user["sub"])))
    session.add(alert)
    record_audit(session, current_user=current_user, action="CREATE", resource_type="lab_critical_alert",
                 resource_id=alert.id, visit_id=order.visit_id, new_value={"values": values})
    return True


async def alert_after_correction(session: AsyncSession, order: LabOrder, result: LabResult, alert: LabCriticalAlert | None,
                                 before: dict, *, reason: str, confirmed: bool, current_user: dict) -> bool:
    """HMS-R050: a corrected critical value alerts the doctor, again if it differs from the one already seen. An alert
    about a value that turned out wrong is closed. Returns whether a doctor is alerted."""
    values = critical_values(order, result)
    if not values:
        if alert is not None and alert.acknowledged_at is None:
            user = await session.get(User, uuid.UUID(str(current_user["sub"])))
            alert.acknowledged_at, alert.acknowledged_by_user_id = datetime.now(timezone.utc), uuid.UUID(str(current_user["sub"]))
            alert.acknowledged_by_name = f"{user.full_name if user else 'Laboratory'} (laboratory)"
            alert.acknowledgement_note = f"The result was corrected: {reason}"[:500]
            record_audit(session, current_user=current_user, action="CLOSE", resource_type="lab_critical_alert",
                         resource_id=alert.id, visit_id=alert.visit_id, old_value={"values": alert.values},
                         new_value={"note": alert.acknowledgement_note})
        return False
    if not (await get_settings(session))["enabled"]:
        return False
    if alert is not None and [(v["key"], v["value"]) for v in alert.values] == [(v["key"], v["value"]) for v in values]:
        return False
    _require_confirmed(values, confirmed)
    old = None
    if alert is None:
        alert = LabCriticalAlert(id=uuid.uuid4(), lab_order_id=order.id, visit_id=order.visit_id)
        session.add(alert)
    else:
        old = {"values": alert.values, "acknowledged_by_name": alert.acknowledged_by_name, "informed_name": alert.informed_name,
               "acknowledged_at": alert.acknowledged_at.isoformat() if alert.acknowledged_at else None,
               "note": alert.acknowledgement_note}
    alert.values, alert.created_at = values, datetime.now(timezone.utc)
    alert.confirmed_by_user_id = uuid.UUID(str(current_user["sub"]))
    alert.acknowledged_at = alert.acknowledged_by_user_id = alert.acknowledged_by_name = alert.acknowledgement_note = None
    alert.informed_name = alert.informed_at = alert.informed_by_user_id = None
    record_audit(session, current_user=current_user, action="UPDATE" if old else "CREATE", resource_type="lab_critical_alert",
                 resource_id=alert.id, visit_id=order.visit_id, old_value=old, new_value={"values": values}, reason=reason)
    return True


def _escalated(settings: dict):
    """SQL condition: the alert waited too long, or the visit has no doctor to wait for."""
    limit = datetime.now(timezone.utc) - timedelta(minutes=settings["escalation_minutes"])
    return or_(LabCriticalAlert.created_at <= limit, Visit.doctor_id.is_(None))


async def _audience(session: AsyncSession, current_user: dict, settings: dict):
    """(SQL condition for the open alerts this user is shown, the user's Doctor record or None)."""
    role, doctor = current_user.get("role"), None
    if role == "doctor":
        doctor = await session.scalar(select(Doctor).where(
            Doctor.user_id == uuid.UUID(str(current_user["sub"])), Doctor.is_active.is_(True)))
        if doctor is None:
            return false(), None
        colleague = and_(Visit.department_id == doctor.department_id, _escalated(settings)) if doctor.department_id else false()
        return or_(Visit.doctor_id == doctor.id, colleague), doctor
    if user_roles.confined_to(current_user, "hospital_admin"):
        return _escalated(settings), None
    return LabCriticalAlert.id.is_not(None), None   # the lab sees all of them, to phone the doctor


async def open_alerts(session: AsyncSession, current_user: dict, facility_id: uuid.UUID) -> list[dict]:
    """Alerts waiting for a doctor that this user should see, the longest waiting first."""
    settings = await get_settings(session)
    condition, doctor = await _audience(session, current_user, settings)
    rows = (await session.execute(
        select(LabCriticalAlert, Visit, Patient, Doctor.full_name, _escalated(settings).label("escalated"))
        .join(Visit, Visit.id == LabCriticalAlert.visit_id).join(Patient, Patient.id == Visit.patient_id)
        .outerjoin(Doctor, Doctor.id == Visit.doctor_id)
        .where(LabCriticalAlert.acknowledged_at.is_(None), Visit.facility_id == facility_id, condition)
        .order_by(LabCriticalAlert.created_at, LabCriticalAlert.id).limit(100))).all()
    return [{
        "id": alert.id, "lab_order_id": alert.lab_order_id, "visit_id": visit.id,
        "patient_name": f"{patient.first_name} {patient.last_name}".strip(), "uhid": patient.uhid,
        "doctor_name": doctor_name, "values": alert.values, "created_at": alert.created_at, "escalated": escalated,
        "is_mine": doctor is not None and visit.doctor_id == doctor.id,
        "can_acknowledge": user_roles.holds(current_user, "doctor", "hospital_admin"),
        "informed_name": alert.informed_name, "informed_at": alert.informed_at,
    } for alert, visit, patient, doctor_name, escalated in rows]


async def _locked(session: AsyncSession, alert_id: uuid.UUID, facility_id: uuid.UUID, *conditions) -> LabCriticalAlert:
    alert = await session.scalar(
        select(LabCriticalAlert).join(Visit, Visit.id == LabCriticalAlert.visit_id)
        .where(LabCriticalAlert.id == alert_id, Visit.facility_id == facility_id, *conditions)
        .with_for_update(of=LabCriticalAlert))
    if alert is None:
        raise HTTPException(status_code=404, detail="Critical result alert not found")
    return alert


async def acknowledge(session: AsyncSession, alert_id: uuid.UUID, *, note: str | None, current_user: dict,
                      facility_id: uuid.UUID) -> LabCriticalAlert:
    """Record who has seen the result. The first acknowledgement stands."""
    condition, doctor = await _audience(session, current_user, await get_settings(session))
    alert = await _locked(session, alert_id, facility_id, condition)
    if alert.acknowledged_at is not None:
        return alert
    note = (note or "").strip() or None
    visit = await session.get(Visit, alert.visit_id)
    if (doctor is None or visit.doctor_id != doctor.id) and len(note or "") < 3:
        raise HTTPException(status_code=422, detail="Write what was done: you are not this patient's doctor")
    user = None if doctor else await session.get(User, uuid.UUID(str(current_user["sub"])))
    alert.acknowledged_at = datetime.now(timezone.utc)
    alert.acknowledged_by_user_id = uuid.UUID(str(current_user["sub"]))
    alert.acknowledged_by_name = doctor.full_name if doctor else (user.full_name if user else "Hospital admin")
    alert.acknowledgement_note = note
    record_audit(session, current_user=current_user, action="ACKNOWLEDGE", resource_type="lab_critical_alert",
                 resource_id=alert.id, visit_id=alert.visit_id, new_value={"note": note})
    return alert


async def record_informed(session: AsyncSession, alert_id: uuid.UUID, *, name: str, current_user: dict,
                          facility_id: uuid.UUID) -> LabCriticalAlert:
    """The lab told someone by phone. The alert stays open until it is acknowledged."""
    alert = await _locked(session, alert_id, facility_id)
    if alert.acknowledged_at is not None:
        raise HTTPException(status_code=409, detail="This result has already been acknowledged")
    alert.informed_name, alert.informed_at = name, datetime.now(timezone.utc)
    alert.informed_by_user_id = uuid.UUID(str(current_user["sub"]))
    record_audit(session, current_user=current_user, action="INFORM", resource_type="lab_critical_alert",
                 resource_id=alert.id, visit_id=alert.visit_id, new_value={"informed_name": name})
    return alert
