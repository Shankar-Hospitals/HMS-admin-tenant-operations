import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.doctor import Doctor
from app.models.tenant.visit import Visit


async def authorized_clinical_visit(
    session: AsyncSession,
    *,
    visit_id: uuid.UUID,
    current_user: dict,
    facility_id: uuid.UUID | None,
) -> Visit:
    stmt = select(Visit).where(Visit.id == visit_id)
    if facility_id is not None:
        stmt = stmt.where(Visit.facility_id == facility_id)
    visit = await session.scalar(stmt)
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    if current_user.get("role") != "doctor" or facility_id is None:
        return visit

    doctor_id = await session.scalar(select(Doctor.id).where(
        Doctor.user_id == uuid.UUID(current_user["sub"]),
        Doctor.is_active.is_(True),
    ))
    if doctor_id is None:
        raise HTTPException(status_code=403, detail="Doctor account is not linked to an active Doctor record")
    if visit.doctor_id != doctor_id:
        raise HTTPException(status_code=404, detail="Visit not found")
    return visit


async def linked_doctor(session: AsyncSession, current_user: dict) -> Doctor:
    """The active Doctor record behind a doctor's login."""
    doctor = await session.scalar(select(Doctor).where(
        Doctor.user_id == uuid.UUID(str(current_user["sub"])),
        Doctor.is_active.is_(True),
    ))
    if doctor is None:
        raise HTTPException(status_code=403, detail="Doctor account is not linked to an active Doctor record")
    return doctor


async def require_assigned_doctor(session: AsyncSession, visit: Visit, current_user: dict) -> None:
    """HMS-R003: a doctor writes only to a visit assigned to them. Other roles are the endpoint's own concern.

    A colleague who has to see the patient takes the visit over first (``services/visit_handover.py``).
    """
    if current_user.get("role") != "doctor":
        return
    doctor = await linked_doctor(session, current_user)
    if visit.doctor_id != doctor.id:
        raise HTTPException(status_code=403, detail="This patient is assigned to another doctor. Take over the visit first.")
