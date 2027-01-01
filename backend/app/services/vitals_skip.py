"""HMS-R045 (BD-17): a patient goes to the doctor without pre-vitals because care cannot wait.

The patient's own doctor or any nurse of the patient's department decides this (decision 1 Jan 2027). A reason is required; it stays on the visit, is audited and shows on the chart. The vitals can still be taken afterwards, while the
patient waits for the doctor or is with the doctor. The hospital admin can turn the whole thing off.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.models.public.user import User
from app.models.tenant.nurse_department import NurseDepartment
from app.models.tenant.visit import Visit, VisitStatus
from app.models.tenant.vitals import Vitals
from app.services import hospital_settings
from app.services.audit_service import record_audit
from app.services.clinical_visit_access import require_assigned_doctor
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService

SETTING_KEY = "vitals_skip"
DEFAULT: dict[str, Any] = {"enabled": True}
REASONS = {"URGENT": "Care cannot wait", "REFUSED": "Patient refused", "NOT_NEEDED": "Not needed for this visit",
           "OTHER": "Other reason"}
WITH_NURSE = (VisitStatus.WAITING_FOR_NURSE.value, VisitStatus.IN_PRE_VITAL.value)
CAN_FOLLOW = (VisitStatus.WAITING_FOR_DOCTOR.value, VisitStatus.IN_CONSULTATION.value)   # vitals may still be taken


async def get_rule(session: AsyncSession) -> dict[str, Any]:
    stored = await hospital_settings.get_setting(session, SETTING_KEY) or {}     # may still hold a list of senior nurses
    return {key: stored.get(key, default) for key, default in DEFAULT.items()}


async def why_not(session: AsyncSession, current_user: dict) -> str | None:
    """Why this user may not skip pre-vitals at all, or None."""
    if not (await get_rule(session))["enabled"]:
        return "This hospital does not allow pre-vitals to be skipped."
    if current_user.get("role") == "doctor" or user_roles.holds(current_user, "nurse"):
        return None
    return "Only the patient's doctor or a nurse can send a patient on without pre-vitals."


async def skip(session: AsyncSession, *, visit_id: uuid.UUID, reason: str, note: str | None, current_user: dict) -> Visit:
    refusal = await why_not(session, current_user)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    visit = await session.scalar(select(Visit).where(Visit.id == visit_id).with_for_update())
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    await require_assigned_doctor(session, visit, current_user)
    if current_user.get("role") != "doctor" and not await session.scalar(select(NurseDepartment.id).where(
            NurseDepartment.user_id == uuid.UUID(str(current_user["sub"])),
            NurseDepartment.department_id == visit.department_id).limit(1)):
        raise HTTPException(status_code=403, detail="The patient is not in one of your departments.")
    if visit.status not in WITH_NURSE:
        raise HTTPException(status_code=409, detail="Only a patient who is still with the nurse can be sent on without pre-vitals.")

    visit.vitals_skipped_at = datetime.now(timezone.utc)
    visit.vitals_skipped_by = uuid.UUID(str(current_user["sub"]))
    visit.vitals_skip_reason, visit.vitals_skip_note = reason, note
    await VisitWorkflowService.transition(
        session, visit, VisitStatus.WAITING_FOR_DOCTOR, current_user.get("sub"),
        VisitTransitionSource.DOCTOR if current_user.get("role") == "doctor" else VisitTransitionSource.NURSE,
        without_vitals=True)
    record_audit(session, current_user=current_user, action="vitals.skipped", resource_type="visit", resource_id=visit.id,
                 patient_id=visit.patient_id, visit_id=visit.id, new_value={"reason": reason, "note": note},
                 reason=REASONS[reason])
    await session.flush()
    return visit


def _taken():
    return select(Vitals.id).where(Vitals.visit_id == Visit.id, Vitals.status == "completed").correlate(Visit).exists()


def owed():
    """Condition on Visit: sent on without vitals, which can still be taken and are not yet complete."""
    return and_(Visit.vitals_skipped_at.is_not(None), Visit.status.in_(CAN_FOLLOW), ~_taken())


def may_follow(visit: Visit) -> bool:
    return visit.vitals_skipped_at is not None and visit.status in CAN_FOLLOW


async def for_visits(session: AsyncSession, visits: Iterable[Visit]) -> dict[uuid.UUID, dict[str, Any]]:
    """What the chart says about each visit that was sent on without vitals."""
    skipped = [v for v in visits if v.vitals_skipped_at is not None]
    if not skipped:
        return {}
    names = dict((await session.execute(select(User.id, User.full_name).where(
        User.id.in_({v.vitals_skipped_by for v in skipped})))).all())
    taken = set(await session.scalars(select(Vitals.visit_id).where(
        Vitals.visit_id.in_([v.id for v in skipped]), Vitals.status == "completed")))
    return {v.id: {"at": v.vitals_skipped_at, "by_name": names.get(v.vitals_skipped_by), "reason": v.vitals_skip_reason,
                   "note": v.vitals_skip_note, "taken_later": v.id in taken} for v in skipped}
