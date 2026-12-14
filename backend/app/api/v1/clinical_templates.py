"""A-28: doctor templates, favourites and order sets.

Doctors keep their own templates; hospital admins keep shared ones (one department, or every doctor).
Applying an Rx set or order set returns items ready to insert into the prescription form; they are saved through
the normal prescription API, so A-26 safety checks and stock rules still apply.
"""
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.clinical_template import ClinicalTemplate
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.lab_test_master import LabTestMaster
from app.models.tenant.medicine_master import MedicineMaster
from app.models.tenant.medicine_product import MedicineProduct
from app.schemas.clinical_template import (
    ClinicalTemplateCreate,
    ClinicalTemplateRead,
    ClinicalTemplateUpdate,
    RxSetApplyRead,
    validate_content,
)
from app.services.audit_service import record_audit

router = APIRouter()

_READERS = ("doctor", "hospital_admin")


async def _doctor_of(session: AsyncSession, current_user: dict) -> Optional[Doctor]:
    if current_user.get("role") != "doctor":
        return None
    doctor = await session.scalar(select(Doctor).where(Doctor.user_id == uuid.UUID(str(current_user["sub"])),
                                                       Doctor.is_active.is_(True)))
    if not doctor:
        raise HTTPException(status_code=403, detail="Doctor account is not linked to an active Doctor record")
    return doctor


def _read(row: ClinicalTemplate) -> ClinicalTemplateRead:
    out = ClinicalTemplateRead.model_validate(row)
    out.scope = "own" if row.owner_doctor_id else ("department" if row.department_id else "hospital")
    return out


def _snapshot(row: ClinicalTemplate) -> dict:
    return {"kind": row.kind, "name": row.name, "owner_doctor_id": str(row.owner_doctor_id) if row.owner_doctor_id else None,
            "department_id": str(row.department_id) if row.department_id else None, "is_active": row.is_active}


async def _visible(session: AsyncSession, template_id: uuid.UUID, current_user: dict) -> ClinicalTemplate:
    row = await session.get(ClinicalTemplate, template_id)
    doctor = await _doctor_of(session, current_user)
    if not row:
        raise HTTPException(status_code=404, detail="Template not found")
    if doctor is not None:
        own = row.owner_doctor_id == doctor.id
        shared = row.owner_doctor_id is None and (row.department_id is None or row.department_id == doctor.department_id)
        if not (own or (shared and row.is_active)):
            raise HTTPException(status_code=404, detail="Template not found")
    return row


@router.get("", response_model=List[ClinicalTemplateRead])
async def list_templates(
    kind: Optional[str] = None,
    include_inactive: bool = False,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*_READERS)),
):
    stmt = select(ClinicalTemplate).order_by(ClinicalTemplate.kind, ClinicalTemplate.name)
    if kind:
        stmt = stmt.where(ClinicalTemplate.kind == kind)
    doctor = await _doctor_of(session, current_user)
    if doctor is not None:
        shared = and_(ClinicalTemplate.owner_doctor_id.is_(None),
                      or_(ClinicalTemplate.department_id.is_(None),
                          ClinicalTemplate.department_id == doctor.department_id))
        stmt = stmt.where(or_(ClinicalTemplate.owner_doctor_id == doctor.id, shared),
                          ClinicalTemplate.is_active.is_(True))
    elif not include_inactive:
        stmt = stmt.where(ClinicalTemplate.is_active.is_(True))
    return [_read(row) for row in (await session.execute(stmt)).scalars().all()]


@router.post("", response_model=ClinicalTemplateRead, status_code=status.HTTP_201_CREATED)
async def create_template(
    payload: ClinicalTemplateCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*_READERS)),
):
    doctor = await _doctor_of(session, current_user)
    if doctor is not None and payload.department_id:
        raise HTTPException(status_code=403, detail="Only a hospital admin can share a template with a department")
    if payload.department_id and not await session.get(Department, payload.department_id):
        raise HTTPException(status_code=422, detail="Department not found")
    row = ClinicalTemplate(
        id=uuid.uuid4(), kind=payload.kind, name=payload.name, content=payload.content, is_active=True,
        owner_doctor_id=doctor.id if doctor else None,
        department_id=None if doctor else payload.department_id,
        created_by=uuid.UUID(str(current_user["sub"])) if current_user.get("sub") else None,
    )
    session.add(row)
    record_audit(session, current_user=current_user, action="CREATE", resource_type="clinical_template",
                 resource_id=row.id, new_value=_snapshot(row))
    await session.commit()
    await session.refresh(row)
    return _read(row)


@router.patch("/{template_id}", response_model=ClinicalTemplateRead)
async def update_template(
    template_id: uuid.UUID,
    payload: ClinicalTemplateUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*_READERS)),
):
    row = await _visible(session, template_id, current_user)
    doctor = await _doctor_of(session, current_user)
    if doctor is not None and row.owner_doctor_id != doctor.id:
        raise HTTPException(status_code=403, detail="Shared templates are managed by the hospital admin")
    if doctor is None and row.owner_doctor_id is not None:
        raise HTTPException(status_code=403, detail="A doctor's own template can only be changed by that doctor")
    before = _snapshot(row)
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.content is not None:
        try:
            row.content = validate_content(row.kind, payload.content)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc).splitlines()[0]) from None
    if payload.is_active is not None:
        row.is_active = payload.is_active
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="clinical_template",
                 resource_id=row.id, old_value=before, new_value=_snapshot(row))
    await session.commit()
    await session.refresh(row)
    return _read(row)


async def _unavailable(session: AsyncSession, item: dict) -> Optional[dict]:
    """None when the item can be prescribed now, else what to report about it."""
    name = item.get("medicine") or None
    if item.get("medicine_product_id"):
        product = await session.get(MedicineProduct, uuid.UUID(str(item["medicine_product_id"])))
        generic = await session.get(GenericMedicine, product.generic_medicine_id) if product else None
        if not product or not product.is_active or not generic or not generic.is_active:
            return {"medicine": name or (product.brand_name if product else None) or "medicine",
                    "reason": "Medicine is no longer active"}
    elif item.get("medicine_master_id"):
        master = await session.get(MedicineMaster, uuid.UUID(str(item["medicine_master_id"])))
        if not master or not master.is_active:
            return {"medicine": name or (master.generic_name if master else None) or "medicine",
                    "reason": "Medicine is no longer active"}
    return None


@router.get("/{template_id}/apply", response_model=RxSetApplyRead)
async def apply_template(
    template_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*_READERS)),
):
    """Items of an Rx set or order set that can be used now; inactive medicines or tests are reported."""
    row = await _visible(session, template_id, current_user)
    items, skipped = [], []
    if row.kind == "rx_set":
        for item in row.content.get("items", []):
            problem = await _unavailable(session, item)
            (skipped if problem else items).append(problem or item)
    elif row.kind == "order_set":
        for test_id in row.content.get("lab_test_ids", []):
            test = await session.get(LabTestMaster, uuid.UUID(str(test_id)))
            if not test or not test.is_active:
                skipped.append({"test_id": str(test_id), "test_name": test.name if test else None,
                                "reason": "Lab test is no longer active"})
            else:
                items.append({"test_id": str(test.id), "test_name": test.name, "test_code": test.code})
    else:
        raise HTTPException(status_code=422, detail="Only Rx sets and order sets are applied this way")
    return RxSetApplyRead(items=items, skipped=skipped,
                          follow_up_days=row.content.get("follow_up_days") if row.kind == "order_set" else None)
