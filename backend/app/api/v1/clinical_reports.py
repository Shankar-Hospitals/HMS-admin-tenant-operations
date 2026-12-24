"""A-54: clinical reports. Read-only; tenant from the verified token. A doctor sees only their own patients."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session, tenant_schema_var
from app.models.tenant.doctor import Doctor
from app.services import clinical_reports, mis_reports
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import tenant_timezone

router = APIRouter()
ROLES = ("hospital_admin", "doctor")


async def _scope(session: AsyncSession, current_user: dict, doctor_id: Optional[uuid.UUID]) -> Optional[uuid.UUID]:
    """Admins may filter by any doctor; a doctor is always limited to themself."""
    if current_user.get("role") != "doctor":
        return doctor_id
    own = await session.scalar(select(Doctor.id).where(Doctor.user_id == actor_id(current_user)))
    if own is None:
        raise HTTPException(status_code=403, detail="No doctor profile for this user")
    if doctor_id is not None and doctor_id != own:
        raise HTTPException(status_code=403, detail="Doctors see only their own patients")
    return own


async def _window(session: AsyncSession, start_date: Optional[date], end_date: Optional[date]):
    tz_name, zone = await tenant_timezone(session, tenant_schema_var.get())
    end_date = end_date or datetime.now(zone).date()
    start_date = start_date or end_date.replace(day=1)
    if end_date < start_date or (end_date - start_date).days >= mis_reports.MAX_RANGE_DAYS:
        raise HTTPException(status_code=422, detail="Date range must be 1 to 366 days, start on or before end")
    start, end = mis_reports.day_window(zone, start_date, end_date)
    return start_date, end_date, tz_name, start, end


@router.get("/top-diagnoses")
async def top_diagnoses(start_date: Optional[date] = None, end_date: Optional[date] = None,
                        limit: int = Query(20, ge=1, le=100),
                        group_by: Optional[Literal["department", "doctor"]] = None,
                        doctor_id: Optional[uuid.UUID] = None, department_id: Optional[uuid.UUID] = None,
                        facility_id: Optional[uuid.UUID] = None, session: AsyncSession = Depends(get_session),
                        current_user: dict = Depends(require_role(*ROLES))):
    """Most frequent final ICD-10 diagnoses. Default period: this month to date."""
    doctor_id = await _scope(session, current_user, doctor_id)
    start_date, end_date, tz_name, start, end = await _window(session, start_date, end_date)
    data = await clinical_reports.top_diagnoses(session, start=start, end=end, limit=limit, group_by=group_by,
                                                doctor_id=doctor_id, department_id=department_id,
                                                facility_id=facility_id)
    return {"start_date": start_date, "end_date": end_date, "timezone": tz_name, **data}


@router.get("/chronic-register")
async def chronic_register(condition: Literal["diabetes", "hypertension"],
                           doctor_id: Optional[uuid.UUID] = None, department_id: Optional[uuid.UUID] = None,
                           facility_id: Optional[uuid.UUID] = None, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role(*ROLES))):
    """Patients ever diagnosed (final ICD-10) with the condition. Lists patients, so each read is audited."""
    doctor_id = await _scope(session, current_user, doctor_id)
    data = await clinical_reports.chronic_register(session, condition=condition, doctor_id=doctor_id,
                                                   department_id=department_id, facility_id=facility_id)
    record_audit(session, current_user=current_user, action="READ", resource_type="chronic_register",
                 new_value={"condition": condition, "patients": data["patients"],
                            "doctor_id": str(doctor_id) if doctor_id else None})
    await session.commit()
    return data


@router.get("/opd-quality")
async def opd_quality(start_date: Optional[date] = None, end_date: Optional[date] = None,
                      doctor_id: Optional[uuid.UUID] = None, department_id: Optional[uuid.UUID] = None,
                      facility_id: Optional[uuid.UUID] = None, session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role(*ROLES))):
    """NABH OPD indicators: waiting time, consultation time, return within 72 hours."""
    doctor_id = await _scope(session, current_user, doctor_id)
    start_date, end_date, tz_name, start, end = await _window(session, start_date, end_date)
    data = await clinical_reports.opd_quality(session, start=start, end=end, doctor_id=doctor_id,
                                              department_id=department_id, facility_id=facility_id)
    return {"start_date": start_date, "end_date": end_date, "timezone": tz_name, **data}
