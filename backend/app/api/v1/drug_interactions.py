"""A-26: hospital-maintained drug–drug interaction table.

Subjects are generic names or therapeutic classes, matched case-insensitively against prescription items.
Pharmacists and hospital admins maintain the table; doctors can read it.
"""
import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.drug_interaction import DrugInteraction
from app.schemas.prescription import DrugInteractionCreate, DrugInteractionRead, DrugInteractionUpdate
from app.services.audit_service import record_audit
from app.services.prescription_safety import normalise

router = APIRouter()

_EDITORS = ("pharmacist", "hospital_admin")


def _snapshot(row: DrugInteraction) -> dict:
    return {"subject_a": row.subject_a, "subject_b": row.subject_b, "severity": row.severity,
            "note": row.note, "is_active": row.is_active}


async def _active_pair_exists(session: AsyncSession, a: str, b: str, exclude: uuid.UUID | None = None) -> bool:
    stmt = select(DrugInteraction.id).where(DrugInteraction.subject_a == a, DrugInteraction.subject_b == b,
                                            DrugInteraction.is_active.is_(True))
    if exclude:
        stmt = stmt.where(DrugInteraction.id != exclude)
    return (await session.execute(stmt)).first() is not None


@router.get("", response_model=List[DrugInteractionRead])
async def list_drug_interactions(
    include_inactive: bool = False,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("doctor", *_EDITORS)),
):
    stmt = select(DrugInteraction).order_by(DrugInteraction.subject_a, DrugInteraction.subject_b)
    if not include_inactive:
        stmt = stmt.where(DrugInteraction.is_active.is_(True))
    return (await session.execute(stmt)).scalars().all()


@router.post("", response_model=DrugInteractionRead, status_code=status.HTTP_201_CREATED)
async def create_drug_interaction(
    payload: DrugInteractionCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*_EDITORS)),
):
    a, b = sorted((normalise(payload.subject_a), normalise(payload.subject_b)))
    if a == b:
        raise HTTPException(status_code=422, detail="An interaction needs two different medicines or classes")
    if await _active_pair_exists(session, a, b):
        raise HTTPException(status_code=409, detail="This pair is already in the interaction table")
    row = DrugInteraction(id=uuid.uuid4(), subject_a=a, subject_b=b, severity=payload.severity,
                          note=(payload.note or "").strip() or None, is_active=True,
                          created_by=uuid.UUID(str(current_user["sub"])) if current_user.get("sub") else None)
    session.add(row)
    record_audit(session, current_user=current_user, action="CREATE", resource_type="drug_interaction",
                 resource_id=row.id, new_value=_snapshot(row))
    await session.commit()
    await session.refresh(row)
    return row


@router.patch("/{interaction_id}", response_model=DrugInteractionRead)
async def update_drug_interaction(
    interaction_id: uuid.UUID,
    payload: DrugInteractionUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*_EDITORS)),
):
    row = await session.get(DrugInteraction, interaction_id)
    if not row:
        raise HTTPException(status_code=404, detail="Interaction not found")
    before = _snapshot(row)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("is_active") and not row.is_active and await _active_pair_exists(
            session, row.subject_a, row.subject_b, exclude=row.id):
        raise HTTPException(status_code=409, detail="This pair is already in the interaction table")
    for key, value in changes.items():
        if value is None and key != "note":
            continue
        setattr(row, key, (value or "").strip() or None if key == "note" else value)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="drug_interaction",
                 resource_id=row.id, old_value=before, new_value=_snapshot(row))
    await session.commit()
    await session.refresh(row)
    return row
