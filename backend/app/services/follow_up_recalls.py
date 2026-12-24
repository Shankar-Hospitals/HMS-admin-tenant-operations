"""A-53: follow-up recall list.

A consultation is due for recall when its ``follow_up_date`` has passed (tenant's today) and the patient has not
come back: no later visit (not cancelled) and no booked appointment made since that visit. Merged or inactive
patient records are left out. Reception records what happened (``follow_up_recalls``): NO_ANSWER and CALLED keep
it on the list; BOOKED and DECLINED take it off.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.tenant.appointment import Appointment
from app.models.tenant.consultation import Consultation
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.follow_up_recall import OPEN_RECALL_STATUSES, RECALL_STATUSES, FollowUpRecall
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit, VisitStatus
from app.services.tariff import tenant_today  # noqa: F401 (tests use svc.tenant_today)

DEFAULT_LOOKBACK_DAYS = 30
# still to come; a checked-in one already made a visit (which counts as coming back)
BOOKED_APPOINTMENT_STATUSES = ("held", "scheduled", "confirmed")


class RecallError(Exception):
    status_code = 409


class RecallInvalid(RecallError):
    status_code = 422


def _due_query(today: date):
    later = aliased(Visit)
    came_back = exists().where(later.patient_id == Visit.patient_id, later.id != Visit.id,
                               later.created_at > Visit.created_at, later.status != VisitStatus.CANCELLED.value)
    booked = exists().where(Appointment.patient_id == Visit.patient_id,
                            Appointment.status.in_(BOOKED_APPOINTMENT_STATUSES),
                            Appointment.created_at > Visit.created_at)
    return (
        select(Consultation, Visit, Patient, Doctor.full_name, Department.name, FollowUpRecall)
        .join(Visit, Visit.id == Consultation.visit_id)
        .join(Patient, Patient.id == Visit.patient_id)
        .outerjoin(Doctor, Doctor.id == Visit.doctor_id)
        .outerjoin(Department, Department.id == Visit.department_id)
        .outerjoin(FollowUpRecall, FollowUpRecall.consultation_id == Consultation.id)
        .where(Consultation.follow_up_date.is_not(None), Consultation.follow_up_date < today,
               Consultation.status == "completed", Visit.status != VisitStatus.CANCELLED.value,
               Patient.is_active.is_(True), Patient.merged_into_id.is_(None), ~came_back, ~booked)
    )


async def due(session: AsyncSession, *, date_from: Optional[date] = None, date_to: Optional[date] = None,
              doctor_id: Optional[uuid.UUID] = None, department_id: Optional[uuid.UUID] = None,
              include_closed: bool = False) -> list[dict]:
    today = await tenant_today(session)
    date_from = date_from or today - timedelta(days=DEFAULT_LOOKBACK_DAYS)
    stmt = _due_query(today).where(Consultation.follow_up_date >= date_from)
    if date_to is not None:
        stmt = stmt.where(Consultation.follow_up_date <= date_to)
    if doctor_id is not None:
        stmt = stmt.where(Visit.doctor_id == doctor_id)
    if department_id is not None:
        stmt = stmt.where(Visit.department_id == department_id)
    if not include_closed:
        stmt = stmt.where((FollowUpRecall.id.is_(None)) | FollowUpRecall.status.in_(OPEN_RECALL_STATUSES))
    stmt = stmt.order_by(Consultation.follow_up_date, Patient.uhid)
    rows = (await session.execute(stmt)).all()
    return [{
        "consultation_id": c.id, "visit_id": v.id, "patient_id": p.id, "uhid": p.uhid,
        "patient_name": " ".join(x for x in (p.first_name, p.last_name) if x), "phone": p.phone,
        "doctor_id": v.doctor_id, "doctor_name": doctor_name, "department_id": v.department_id,
        "department_name": department_name, "follow_up_date": c.follow_up_date,
        "days_overdue": (today - c.follow_up_date).days,
        "recall_status": r.status if r else None, "recall_note": r.note if r else None,
        "attempts": r.attempts if r else 0, "last_contacted_at": r.last_contacted_at if r else None,
    } for c, v, p, doctor_name, department_name, r in rows]


async def record(session: AsyncSession, *, consultation_id: uuid.UUID, status: str, note: Optional[str],
                 appointment_id: Optional[uuid.UUID], by: uuid.UUID) -> tuple[FollowUpRecall, Optional[str]]:
    """Record a contact outcome. Returns ``(recall, previous status)``."""
    if status not in RECALL_STATUSES:
        raise RecallInvalid("Unknown status")
    found = (await session.execute(
        select(Consultation, Visit).join(Visit, Visit.id == Consultation.visit_id)
        .where(Consultation.id == consultation_id))).first()
    if found is None:
        raise RecallInvalid("Consultation not found")
    consultation, visit = found
    if consultation.follow_up_date is None:
        raise RecallError("This consultation has no follow-up date")
    if appointment_id is not None:
        appt = await session.get(Appointment, appointment_id)
        if appt is None or appt.patient_id != visit.patient_id:
            raise RecallInvalid("The appointment is not this patient's")
    recall = await session.scalar(select(FollowUpRecall).where(FollowUpRecall.consultation_id == consultation_id)
                                  .with_for_update())
    previous = recall.status if recall else None
    now = datetime.now(timezone.utc)
    if recall is None:
        recall = FollowUpRecall(id=uuid.uuid4(), consultation_id=consultation_id, patient_id=visit.patient_id,
                                status=status, attempts=0, last_contacted_at=now, last_contacted_by=by)
        session.add(recall)
    recall.status, recall.note = status, (note or "").strip() or None
    recall.attempts = (recall.attempts or 0) + 1
    recall.last_contacted_at, recall.last_contacted_by = now, by
    if appointment_id is not None:
        recall.appointment_id = appointment_id
    await session.flush()
    return recall, previous


__all__ = ["DEFAULT_LOOKBACK_DAYS", "RecallError", "RecallInvalid", "due", "record"]
