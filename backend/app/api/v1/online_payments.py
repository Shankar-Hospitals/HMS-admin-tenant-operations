"""HMS-R047: money patients paid while booking that no bill took. Billing returns it."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_feature, require_role
from app.db.engine import get_session
from app.schemas.invoice import RefundByHand
from app.services import prepayments

router = APIRouter(dependencies=[Depends(require_feature("billing"))])
billing = require_role("billing_officer", "hospital_admin")


class OnlinePaymentToReturn(BaseModel):
    id: uuid.UUID
    patient_id: uuid.UUID
    patient_name: str
    uhid: Optional[str]
    doctor_name: str
    slot_time: datetime
    paid_at: datetime
    paid: Decimal
    to_return: Decimal
    no_show: bool                     # the patient did not come: whether to return it is the hospital's choice
    reason: Optional[str]
    failure: Optional[str]            # Razorpay refused, or did not answer


@router.get("/online-payments", response_model=list[OnlinePaymentToReturn])
async def to_return(session: AsyncSession = Depends(get_session), _: dict = Depends(billing)):
    """Oldest first, at most 200."""
    return [OnlinePaymentToReturn(
        id=p.id, patient_id=patient.id, patient_name=f"{patient.first_name} {patient.last_name or ''}".strip(), uhid=patient.uhid,
        doctor_name=doctor.full_name, slot_time=appt.slot_time, paid_at=p.paid_at, paid=p.amount, to_return=prepayments.left(p),
        no_show=p.status == "paid", reason=p.return_reason, failure=p.failure,
    ) for p, appt, patient, doctor in await prepayments.to_return(session)]


@router.post("/online-payments/{prepayment_id}/return", status_code=status.HTTP_204_NO_CONTENT)
async def send_back(prepayment_id: uuid.UUID, session: AsyncSession = Depends(get_session), current_user: dict = Depends(billing)):
    """Through Razorpay, to the card or account the money came from. The worker sends it; a refusal comes back to the list."""
    await prepayments.give_back(session, prepayment_id, current_user, by_hand=False, note=None)


@router.post("/online-payments/{prepayment_id}/returned-by-hand", status_code=status.HTTP_204_NO_CONTENT)
async def returned_by_hand(prepayment_id: uuid.UUID, payload: RefundByHand, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(billing)):
    """It was returned in another way; ``note`` says how."""
    await prepayments.give_back(session, prepayment_id, current_user, by_hand=True, note=payload.note)
