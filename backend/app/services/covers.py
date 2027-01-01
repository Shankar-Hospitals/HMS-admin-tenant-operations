"""HMS-R053: who pays for a consultation besides the patient: a check-up package first, then a health card.

A free follow-up is decided before this (``follow_up``) and uses up neither.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import Invoice, InvoiceLine
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit
from app.services import health_cards, packages, tariff
from app.services.invoice_lines import Cover, consultation_line, d, replace_line


async def preview(session: AsyncSession, patient_id: uuid.UUID, doctor: Doctor, fee: Decimal, on: date) -> Cover | None:
    """What check-in on that day would take off the fee. Nothing is used up."""
    if name := await packages.covering(session, patient_id, doctor, on):
        return Cover(fee, f"part of {name}", "package")
    return await health_cards.for_consultation(session, patient_id, fee, on)


async def use(session: AsyncSession, visit: Visit, doctor: Doctor, fee: Decimal, *, bought_now: bool = False) -> Cover | None:
    """Take it: a consultation of the package, or a free one of the card, now belongs to this visit."""
    if name := await packages.use_consultation(session, visit, doctor, bought_now=bought_now):
        return Cover(fee, f"part of {name}", "package")
    return await health_cards.for_consultation(session, visit.patient_id, fee, await tariff.tenant_today(session), visit=visit,
                                               bought_now=bought_now)


async def release(session: AsyncSession, visit: Visit) -> None:
    """The visit goes to another doctor: what it used can be used again."""
    await packages.release_consultation(session, visit)
    await health_cards.release(session, visit)


async def lower_todays_fee(session: AsyncSession, visit: Visit, bill: Invoice) -> None:
    """A package or card was just added to the visit's bill: it also covers the fee of today's doctor there, unless money
    was already taken or the fee was lowered before."""
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    if doctor is None or d(bill.paid_amount) > 0:
        return
    line = await session.scalar(select(InvoiceLine).outerjoin(Service, Service.id == InvoiceLine.service_id).where(
        InvoiceLine.invoice_id == bill.id, InvoiceLine.source == "consultation",
        or_(Service.doctor_id == doctor.id, InvoiceLine.source_ref == f"consultation:{doctor.id}")).limit(1))
    if line is None or d(line.total) == 0 or d(line.discount) > 0:
        return
    cover = await use(session, visit, doctor, d(line.rate), bought_now=True)
    if cover is not None:
        lowered = await consultation_line(session, doctor, d(line.rate), cover=cover)
        lowered.source_ref = line.source_ref
        await replace_line(session, bill, line, lowered)
