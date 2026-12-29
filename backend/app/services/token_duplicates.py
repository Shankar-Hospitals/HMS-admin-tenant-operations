"""HMS-R012: the same walk-in submitted twice gives one token; a second open visit needs a reason.

Submissions for one patient are taken one at a time (lock on the patient row, held until the caller's commit), so two
identical requests cannot both find that nothing was issued yet.
"""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.queue import QueueTokenCreate
from app.services.token_allocation import tenant_local_date

OPEN = (VisitStatus.REGISTERED.value, VisitStatus.WAITING_FOR_NURSE.value, VisitStatus.IN_PRE_VITAL.value,
        VisitStatus.WAITING_FOR_DOCTOR.value, VisitStatus.IN_CONSULTATION.value)


async def already_issued(session: AsyncSession, payload: QueueTokenCreate) -> QueueToken | None:
    """Lock the patient, then return the token this very submission already got."""
    await session.execute(select(Patient.id).where(Patient.id == payload.patient_id).with_for_update(key_share=True))
    if not payload.idempotency_key:
        return None
    token = await session.scalar(select(QueueToken).where(QueueToken.idempotency_key == payload.idempotency_key))
    if token is not None and token.patient_id != payload.patient_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This form was already used for another patient. Open the form again.")
    return token


async def open_visit_today(session: AsyncSession, payload: QueueTokenCreate, tenant_timezone: str | None) -> QueueToken | None:
    """The patient's token of today whose visit with this doctor (or, without a doctor, department) is still open."""
    stmt = select(QueueToken).join(Visit, Visit.id == QueueToken.visit_id).where(
        QueueToken.patient_id == payload.patient_id, QueueToken.token_date == tenant_local_date(tenant_timezone),
        QueueToken.status != "cancelled", Visit.status.in_(OPEN))
    if payload.doctor_id:
        stmt = stmt.where(Visit.doctor_id == payload.doctor_id)
    else:
        stmt = stmt.where(Visit.doctor_id.is_(None), Visit.department_id.is_not_distinct_from(payload.department_id))
    return await session.scalar(stmt.order_by(QueueToken.issued_at.desc()).limit(1))


async def refusal(session: AsyncSession, token: QueueToken) -> HTTPException:
    name = await session.scalar(select(Doctor.full_name).where(Doctor.id == token.doctor_id)) if token.doctor_id else None
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
        "code": "open_visit_exists",
        "message": f"This patient already has token {token.token_no}{f' with {name}' if name else ''} today, and that visit "
                   "is still open. To issue a second token, give a reason.",
        "token_id": str(token.id),
        "token_no": token.token_no,
    })

