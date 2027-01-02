"""HMS-R053: the check-up packages and health cards of a patient, for the desk. They are sold through ``POST /billing``."""
import uuid
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.patient import Patient
from app.schemas.tariff import PackageExtend, SoldCard, SoldPackage
from app.services import health_cards, packages

router = APIRouter()


@router.get("", response_model=List[SoldPackage])
async def patient_packages(
    patient_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    """Newest first: what was paid, which parts are done and which are open."""
    if await session.get(Patient, patient_id) is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    return await packages.of_patient(session, patient_id)


@router.get("/cards", response_model=List[SoldCard])
async def patient_cards(
    patient_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    """Newest first, with the free consultations that are left. Cards taken back are left out."""
    if await session.get(Patient, patient_id) is None:
        raise HTTPException(status_code=404, detail="Patient not found")
    return await health_cards.of_patient(session, patient_id)


@router.post("/{package_id}/valid-until", response_model=SoldPackage)
async def extend_package(
    package_id: uuid.UUID,
    payload: PackageExtend,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    """Give the patient more (or less) time for the consultations of a package, with a reason."""
    sold = await packages.extend(session, package_id, payload.valid_until, payload.reason.strip(), current_user)
    await session.commit()
    return next(p for p in await packages.of_patient(session, sold.patient_id) if p["id"] == package_id)
