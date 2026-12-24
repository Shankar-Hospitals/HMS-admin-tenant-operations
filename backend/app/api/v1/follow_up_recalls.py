"""A-53: follow-up recall list — patients whose follow-up date passed without a visit."""
import uuid
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.schemas.follow_up_recall import RecallItem, RecallRead, RecallUpdate
from app.services import follow_up_recalls as svc
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit

router = APIRouter()
VIEW_ROLES = ("receptionist", "hospital_admin")
EDIT_ROLES = ("receptionist", "hospital_admin")


@router.get("", response_model=List[RecallItem])
async def recall_list(date_from: Optional[date] = None, date_to: Optional[date] = None,
                      doctor_id: Optional[uuid.UUID] = None, department_id: Optional[uuid.UUID] = None,
                      include_closed: bool = False, session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role(*VIEW_ROLES))):
    """Due follow-ups, oldest first. Default window: the last 30 days up to yesterday. ``include_closed``
    also lists the ones marked booked or declined."""
    if date_from and date_to and date_to < date_from:
        raise HTTPException(status_code=422, detail="date_to is before date_from")
    return await svc.due(session, date_from=date_from, date_to=date_to, doctor_id=doctor_id,
                         department_id=department_id, include_closed=include_closed)


@router.post("/{consultation_id}", response_model=RecallRead)
async def record_recall(consultation_id: uuid.UUID, payload: RecallUpdate,
                        session: AsyncSession = Depends(get_session),
                        current_user: dict = Depends(require_role(*EDIT_ROLES))):
    """Record a call outcome: NO_ANSWER / CALLED keep it on the list; BOOKED / DECLINED take it off."""
    try:
        recall, previous = await svc.record(session, consultation_id=consultation_id, status=payload.status,
                                            note=payload.note, appointment_id=payload.appointment_id,
                                            by=actor_id(current_user))
    except svc.RecallError as exc:
        await session.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="follow_up_recall",
                 resource_id=recall.id, patient_id=recall.patient_id,
                 old_value={"status": previous}, new_value={"status": recall.status, "attempts": recall.attempts},
                 reason=recall.note)
    await session.commit()
    return recall
