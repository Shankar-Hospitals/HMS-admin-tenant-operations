"""A-52: patient merge — admin merges a duplicate UHID into the record kept, and can undo it."""
import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.patient import Patient
from app.models.tenant.patient_merge import PatientMerge
from app.schemas.patient_merge import (
    PatientMergeCreate, PatientMergePreview, PatientMergeRead, PatientMergeUndo, merge_read,
)
from app.services import patient_merge as svc
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit

router = APIRouter()
ADMIN = ("hospital_admin",)


def _err(exc: svc.MergeError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/preview", response_model=PatientMergePreview)
async def merge_preview(source_id: uuid.UUID, target_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                        current_user: dict = Depends(require_role(*ADMIN))):
    """What a merge would move: row counts per kind. Changes nothing."""
    source, target = await session.get(Patient, source_id), await session.get(Patient, target_id)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    if source_id == target_id:
        raise HTTPException(status_code=422, detail="Choose two different patients")
    return {"source_patient_id": source.id, "source_uhid": source.uhid, "target_patient_id": target.id,
            "target_uhid": target.uhid, "counts": await svc.preview(session, source_id, target_id)}


@router.post("", response_model=PatientMergeRead, status_code=status.HTTP_201_CREATED)
async def merge_patients(payload: PatientMergeCreate, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role(*ADMIN))):
    try:
        record = await svc.merge(session, source_id=payload.source_patient_id, target_id=payload.target_patient_id,
                                 reason=payload.reason, merged_by=actor_id(current_user))
    except svc.MergeError as exc:
        await session.rollback()
        raise _err(exc) from exc
    counts = {k: len(v) for k, v in record.moved.items()}
    record_audit(session, current_user=current_user, action="MERGE", resource_type="patient_merge",
                 resource_id=record.id, patient_id=record.target_patient_id,
                 old_value={"source_patient_id": str(record.source_patient_id), "source_uhid": record.source_uhid},
                 new_value={"target_patient_id": str(record.target_patient_id), "target_uhid": record.target_uhid,
                            "moved": counts}, reason=record.reason)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="patient",
                 resource_id=record.source_patient_id, patient_id=record.source_patient_id,
                 old_value={"is_active": True, "merged_into_id": None},
                 new_value={"is_active": False, "merged_into_id": str(record.target_patient_id)}, reason=record.reason)
    await session.commit()
    return merge_read(record)


@router.get("", response_model=List[PatientMergeRead])
async def list_merges(limit: int = 50, session: AsyncSession = Depends(get_session),
                      current_user: dict = Depends(require_role(*ADMIN))):
    rows = (await session.execute(select(PatientMerge).order_by(PatientMerge.merged_at.desc())
                                  .limit(min(max(limit, 1), 200)))).scalars().all()
    return [merge_read(r) for r in rows]


@router.post("/{merge_id}/undo", response_model=PatientMergeRead)
async def undo_merge(merge_id: uuid.UUID, payload: PatientMergeUndo, session: AsyncSession = Depends(get_session),
                     current_user: dict = Depends(require_role(*ADMIN))):
    """Move back exactly the rows the merge moved and reactivate the duplicate. Rows added since stay put."""
    record = await session.scalar(select(PatientMerge).where(PatientMerge.id == merge_id).with_for_update())
    if record is None:
        raise HTTPException(status_code=404, detail="Merge not found")
    try:
        await svc.undo(session, record, by=actor_id(current_user), reason=payload.reason)
    except svc.MergeError as exc:
        await session.rollback()
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="UNMERGE", resource_type="patient_merge",
                 resource_id=record.id, patient_id=record.target_patient_id,
                 old_value={"status": "MERGED"}, new_value={"status": "UNDONE"}, reason=record.undo_reason)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="patient",
                 resource_id=record.source_patient_id, patient_id=record.source_patient_id,
                 old_value={"is_active": False, "merged_into_id": str(record.target_patient_id)},
                 new_value={"is_active": True, "merged_into_id": None}, reason=record.undo_reason)
    await session.commit()
    return merge_read(record)
