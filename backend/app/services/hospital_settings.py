"""Per-hospital settings stored in the tenant schema (A-17)."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.patient_allergy import HospitalSetting

SHOW_DIAGNOSIS_ON_PATIENT_COPY = "show_diagnosis_on_patient_copy"
PATIENT_SCREEN_ENABLED = "patient_screen_enabled"   # A-58
OPINION_FEES = "opinion_fees"   # A-64: amount as a string
BILL_FREE_TEXT = "bill_free_text"   # HMS-R043: who may type a charge: "billing" or "counter" (reception too)
ONLINE_REFUNDS = "online_refunds"   # HMS-R044: "manual" (recorded only) or "automatic" (sent to Razorpay)
LAB_PAYMENT = "lab_payment"   # HMS-R070: OPD lab tests are paid "first", or "later" (the lab may start at once)
FEEDBACK_REQUESTS = "feedback_requests"   # HMS-R049: ask patients by message how the visit was
TALLY_NAMES = "tally_names"   # A-33: names of ledgers and voucher types in Tally, where they differ from the usual ones
DEFAULTS: dict[str, Any] = {SHOW_DIAGNOSIS_ON_PATIENT_COPY: True, PATIENT_SCREEN_ENABLED: False,
                            OPINION_FEES: {"review_fee": "0"}, BILL_FREE_TEXT: "billing", ONLINE_REFUNDS: "manual",
                            LAB_PAYMENT: "first", FEEDBACK_REQUESTS: False}


async def get_setting(session: AsyncSession, key: str) -> Any:
    row = await session.get(HospitalSetting, key)
    return row.value if row is not None else DEFAULTS.get(key)


async def set_setting(session: AsyncSession, key: str, value: Any, *, updated_by: uuid.UUID | None) -> Any:
    row = await session.get(HospitalSetting, key)
    if row is None:
        session.add(HospitalSetting(key=key, value=value, updated_by=updated_by))
    else:
        row.value = value
        row.updated_by = updated_by
    return value
