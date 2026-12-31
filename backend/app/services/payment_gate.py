"""HMS-R043 (BD-06): is the bill paid before the doctor calls the patient in?

Each department chooses ``payment_rule``: ``off``, ``warn`` (default: the doctor's list says the bill is not paid) or
``block`` (the patient cannot be called in until it is). Only the visit's own bill counts, never a pharmacy bill. A token
marked as an emergency is never held back.
"""
from __future__ import annotations

import uuid
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.department import Department
from app.models.tenant.invoice import CLOSED_INVOICE_STATUSES, VISIT_BILL_SOURCE, Invoice
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus

BEFORE_DOCTOR = (VisitStatus.REGISTERED.value, VisitStatus.WAITING_FOR_NURSE.value, VisitStatus.IN_PRE_VITAL.value,
                 VisitStatus.WAITING_FOR_DOCTOR.value)
UNPAID = "The bill of this visit is not paid yet, and this department sees patients after payment. Send the patient to " \
         "billing. If care cannot wait, ask the desk to mark the token as an emergency."


async def notices(session: AsyncSession, visits: Iterable[Visit]) -> dict[uuid.UUID, str]:
    """``warn`` or ``block`` for each visit that is still to see the doctor and has an unpaid bill."""
    waiting = {v.id: v for v in visits if v.status in BEFORE_DOCTOR}
    if not waiting:
        return {}
    unpaid = set(await session.scalars(select(Invoice.visit_id).where(
        Invoice.visit_id.in_(waiting), Invoice.source == VISIT_BILL_SOURCE,
        Invoice.status.not_in(CLOSED_INVOICE_STATUSES), Invoice.total > Invoice.paid_amount)))
    if not unpaid:
        return {}
    departments = {waiting[i].department_id for i in unpaid} - {None}
    rules = dict((await session.execute(select(Department.id, Department.payment_rule).where(
        Department.id.in_(departments)))).all()) if departments else {}
    emergencies = set(await session.scalars(select(QueueToken.visit_id).where(
        QueueToken.visit_id.in_(unpaid), QueueToken.priority == "emergency", QueueToken.status != "cancelled")))
    found = {}
    for visit_id in unpaid:
        rule = rules.get(waiting[visit_id].department_id, "warn")
        if rule != "off":
            found[visit_id] = "warn" if visit_id in emergencies else rule
    return found


async def require_paid(session: AsyncSession, visit: Visit) -> None:
    """Call before a visit moves to IN_CONSULTATION."""
    if (await notices(session, [visit])).get(visit.id) == "block":
        raise HTTPException(status_code=402, detail=UNPAID)
