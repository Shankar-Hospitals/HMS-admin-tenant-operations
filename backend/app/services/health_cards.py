"""HMS-R053: health cards. Sold to a patient through the bill like any service, paid, and from then on HMS applies them by itself.

A card gives a number of free consultations, a percentage off consultations and a percentage off lab tests, never off
medicines or a check-up package. It counts from the day it is sold until its last day, and only while it is paid. On the
visit that buys it, the consultation fee on the same unpaid bill is lowered at once. Bought again before it ends, the new
card starts the day after the old one. With more than one card the patient gets the best of each.
"""
from __future__ import annotations

import uuid
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.health_card import CardTerms, PatientCard, PatientCardVisit
from app.models.tenant.invoice import Invoice, InvoiceLine
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit, VisitStatus
from app.services import tariff
from app.services.audit_service import record_audit
from app.services.invoice_lines import ZERO, Cover, d, q
from app.services.packages import standing

GIVES = ("consultation_percent", "lab_percent", "free_consultations")


def last_day(start: date, months: int) -> date:
    """A card of 12 months sold on 1 March counts until 28 February."""
    month = start.month - 1 + months
    year, month = start.year + month // 12, month % 12 + 1
    end = monthrange(year, month)[1]
    return date(year, month, start.day) - timedelta(days=1) if start.day <= end else date(year, month, end)


def _percent(value: Decimal) -> str:
    return f"{d(value).normalize():f}%"


async def terms(session: AsyncSession, service_id: uuid.UUID) -> CardTerms | None:
    return await session.get(CardTerms, service_id)


async def set_terms(session: AsyncSession, service: Service, values: dict) -> CardTerms:
    """For new sales; a card already sold keeps its own."""
    row = await session.get(CardTerms, service.id, with_for_update=True)
    if row is None:
        row = CardTerms(service_id=service.id)
        session.add(row)
    for name, value in values.items():
        setattr(row, name, value)
    await session.flush()
    return row


async def sell(session: AsyncSession, visit: Visit, bill: Invoice, line: InvoiceLine, service: Service, current_user: dict) -> PatientCard:
    gives = await terms(session, service.id)
    if gives is None:
        raise HTTPException(status_code=409, detail=f"Nobody has entered yet what {service.name} gives. An administrator does this on the price list")
    if d(line.qty) != 1:
        raise HTTPException(status_code=422, detail=f"{service.name} is for one patient. Add it once")
    today = await tariff.tenant_today(session)
    earlier = [c for c in await _cards(session, visit.patient_id) if c.service_id == service.id and c.valid_until >= today]
    if any(c.visit_id == visit.id for c in earlier):
        raise HTTPException(status_code=409, detail=f"{service.name} is already on this visit's bill")
    start = max([today, *(c.valid_until + timedelta(days=1) for c in earlier)])
    card = PatientCard(id=uuid.uuid4(), patient_id=visit.patient_id, visit_id=visit.id, service_id=service.id, invoice_line_id=line.id,
                       name=service.name, valid_from=start, valid_until=last_day(start, gives.months),
                       sold_by=uuid.UUID(str(current_user["sub"])), **{name: getattr(gives, name) for name in GIVES})
    session.add(card)
    await session.flush()
    record_audit(session, current_user=current_user, action="CREATE", resource_type="patient_card", resource_id=card.id,
                 patient_id=visit.patient_id, visit_id=visit.id,
                 new_value={"card": service.code, "valid_from": str(card.valid_from), "valid_until": str(card.valid_until)})
    return card


async def _cards(session: AsyncSession, patient_id: uuid.UUID, *, lock: bool = False) -> list[PatientCard]:
    """Newest first, without the ones that were cancelled or refunded."""
    stmt = select(PatientCard).where(PatientCard.patient_id == patient_id).order_by(PatientCard.created_at.desc(), PatientCard.id)
    found = list(await session.scalars(stmt.with_for_update() if lock else stmt))
    states = await standing(session, [c.id for c in found], PatientCard)
    return [c for c in found if states[c.id] != "ended"]


async def _usable(session: AsyncSession, patient_id: uuid.UUID, on: date, *, lock: bool, bought_on: uuid.UUID | None = None) -> list[PatientCard]:
    cards = [c for c in await _cards(session, patient_id, lock=lock) if c.valid_from <= on <= c.valid_until]
    states = await standing(session, [c.id for c in cards], PatientCard)
    return [c for c in cards if states[c.id] == "paid" or (bought_on is not None and c.visit_id == bought_on)]


async def _used(session: AsyncSession, cards: list[PatientCard]) -> dict[uuid.UUID, int]:
    return dict((await session.execute(
        select(PatientCardVisit.patient_card_id, func.count()).join(Visit, Visit.id == PatientCardVisit.visit_id)
        .where(PatientCardVisit.patient_card_id.in_([c.id for c in cards]), Visit.status != VisitStatus.CANCELLED.value)
        .group_by(PatientCardVisit.patient_card_id))).all()) if cards else {}


async def for_consultation(session: AsyncSession, patient_id: uuid.UUID, fee: Decimal, on: date, *, visit: Visit | None = None,
                           bought_now: bool = False) -> Cover | None:
    """What a card takes off this fee. With ``visit`` a free consultation is used up by it (the cards are locked)."""
    cards = await _usable(session, patient_id, on, lock=visit is not None, bought_on=visit.id if visit is not None and bought_now else None)
    used = await _used(session, cards)
    for card in sorted(cards, key=lambda c: c.valid_until):
        if used.get(card.id, 0) < card.free_consultations:
            if visit is not None:
                session.add(PatientCardVisit(patient_card_id=card.id, visit_id=visit.id))
                await session.flush()
            return Cover(fee, f"free with {card.name}", "card")
    best = max(cards, key=lambda c: c.consultation_percent, default=None)
    if best is None or best.consultation_percent <= 0:
        return None
    return Cover(q(fee * best.consultation_percent / 100), f"{best.name}, {_percent(best.consultation_percent)} off", "card")


async def release(session: AsyncSession, visit: Visit) -> None:
    for use in await session.scalars(select(PatientCardVisit).where(PatientCardVisit.visit_id == visit.id)):
        await session.delete(use)
    await session.flush()


async def lab_discount(session: AsyncSession, patient_id: uuid.UUID) -> tuple[Decimal, str]:
    """The percentage off lab tests today, and the words for the bill."""
    cards = await _usable(session, patient_id, await tariff.tenant_today(session), lock=False)
    best = max(cards, key=lambda c: c.lab_percent, default=None)
    if best is None or best.lab_percent <= 0:
        return ZERO, ""
    return d(best.lab_percent), f" ({best.name}, {_percent(best.lab_percent)} off)"


async def of_patient(session: AsyncSession, patient_id: uuid.UUID) -> list[dict]:
    """For the desk: the cards of a patient that were not taken back, newest first."""
    cards, today = (await _cards(session, patient_id))[:20], await tariff.tenant_today(session)
    states, used = await standing(session, [c.id for c in cards], PatientCard), await _used(session, cards)
    return [{"id": c.id, "name": c.name, "valid_from": c.valid_from, "valid_until": c.valid_until, "free_left": c.free_consultations - used.get(c.id, 0),
             **{name: getattr(c, name) for name in GIVES},
             "state": "unpaid" if states[c.id] == "unpaid" else "expired" if c.valid_until < today else "later" if c.valid_from > today else "active"}
            for c in cards]
