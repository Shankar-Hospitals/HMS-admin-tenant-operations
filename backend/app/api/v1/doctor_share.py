"""A-32 (HMS-R053): share of consultants. Finance and the administrator see everyone's, a doctor only their own."""
import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.schemas.doctor_share import (
    DoctorTerms,
    Month,
    ProcedureShareIn,
    ProcedureShareRead,
    ProcedureShares,
    ShareClose,
    ShareStatement,
    ShareTermsIn,
    ShareTermsRead,
)
from app.services import doctor_share as svc
from app.services.clinical_visit_access import linked_doctor

router = APIRouter()
require_finance = require_role("billing_officer", "hospital_admin")


@router.get("/terms", response_model=List[DoctorTerms])
async def share_terms(session: AsyncSession = Depends(get_session), _: dict = Depends(require_finance)):
    return await svc.terms(session)


@router.put("/terms/{doctor_id}", response_model=ShareTermsRead)
async def save_share_terms(
    doctor_id: uuid.UUID,
    payload: ShareTermsIn,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """Counts for the statements from ``effective_from`` (the first day of a month that is not closed)."""
    row = await svc.set_terms(session, doctor_id, current_user=current_user, **payload.model_dump())
    await session.commit()
    return row


@router.get("/procedures", response_model=List[ProcedureShares])
async def procedure_shares(session: AsyncSession = Depends(get_session), _: dict = Depends(require_finance)):
    return await svc.procedures(session)


@router.put("/procedures/{service_id}", response_model=ProcedureShareRead)
async def save_procedure_share(
    service_id: uuid.UUID,
    payload: ProcedureShareIn,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    """What any consultant gets for doing this procedure, from a month on."""
    row = await svc.set_procedure(session, service_id, current_user=current_user, **payload.model_dump())
    await session.commit()
    return row


@router.get("/statement", response_model=ShareStatement)
async def share_statement(
    month: Month,
    doctor_id: Optional[uuid.UUID] = Query(None, description="One doctor, with every charge"),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_finance),
):
    return await svc.statement(session, month, doctor_id, lines=doctor_id is not None)


@router.get("/mine", response_model=ShareStatement)
async def my_share(month: Month, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_role("doctor"))):
    """The signed-in doctor's own statement."""
    found = await svc.statement(session, month, (await linked_doctor(session, current_user)).id, lines=True)
    return {**found, "can_close": False}


@router.post("/close", response_model=ShareStatement)
async def close_share_month(
    payload: ShareClose,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_finance),
):
    """Keep a month as it is now. Months are closed in order, after they are over, and stay closed."""
    await svc.close(session, payload.month, payload.expected_total, current_user)
    await session.commit()
    return await svc.statement(session, payload.month)
