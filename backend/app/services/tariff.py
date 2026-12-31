"""A-13: tariff lookups and the bridge from the legacy fee/price columns.

Price resolution for a service on a date (``resolve_price``), most specific first:

1. the requested rate plan, the given facility;
2. the requested rate plan, all facilities (``facility_id IS NULL``);
3. the default (general) plan, the given facility;
4. the default plan, all facilities.

A price row applies on ``on`` when ``effective_from <= on`` and ``effective_to`` is NULL or ``>= on``.
An inactive requested plan is skipped (falls back to the default plan). ``None`` means no price at all.

Consultation fees and lab prices are read through ``consultation_fee`` / ``lab_test_price``. A doctor or lab
test that has no linked service yet (created outside the API) still prices from the legacy column.
Editing ``doctors.consultation_fee`` / ``lab_test_master.price`` through the API calls ``sync_*``, which
starts a new default-plan, all-facility price from that day so the tariff stays authoritative.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.models.tenant.doctor import Doctor
from app.models.tenant.lab_test_master import LabTestMaster
from app.models.tenant.tariff import RatePlan, Service, ServicePrice
from app.services import hospital_settings
from app.services.hospital_day import hospital_today as tenant_today

CENT = Decimal("0.01")
DEFAULT_SAC = "9993"  # human health services; clinical-establishment services are GST-exempt (0 %)


@dataclass(frozen=True)
class PriceQuote:
    service_id: uuid.UUID
    rate_plan_id: uuid.UUID
    facility_id: uuid.UUID | None
    service_price_id: uuid.UUID
    amount: Decimal
    effective_from: date
    effective_to: date | None
    fell_back_to_general: bool


def money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT)


async def default_plan(session: AsyncSession) -> RatePlan | None:
    return await session.scalar(select(RatePlan).where(RatePlan.is_default.is_(True)))


async def require_assignable_plan(session: AsyncSession, rate_plan_id: uuid.UUID | None) -> RatePlan | None:
    """A plan given by staff (patient registration, price rows) must exist and be active."""
    if rate_plan_id is None:
        return None
    plan = await session.get(RatePlan, rate_plan_id)
    if plan is None or not plan.is_active:
        raise HTTPException(status_code=422, detail="Rate plan not found or inactive")
    return plan


async def _price_row(session, service_id, plan_id, facility_id, on) -> ServicePrice | None:
    facility_clause = (ServicePrice.facility_id.is_(None) if facility_id is None
                       else ServicePrice.facility_id == facility_id)
    return await session.scalar(select(ServicePrice).where(
        ServicePrice.service_id == service_id,
        ServicePrice.rate_plan_id == plan_id,
        facility_clause,
        ServicePrice.effective_from <= on,
        or_(ServicePrice.effective_to.is_(None), ServicePrice.effective_to >= on),
    ).order_by(ServicePrice.effective_from.desc()).limit(1))


async def resolve_price(session: AsyncSession, service_id: uuid.UUID, *, rate_plan_id: uuid.UUID | None,
                        facility_id: uuid.UUID | None, on: date) -> PriceQuote | None:
    general = await default_plan(session)
    plan_ids: list[uuid.UUID] = []
    if rate_plan_id is not None:
        requested = await session.get(RatePlan, rate_plan_id)
        if requested is not None and requested.is_active:
            plan_ids.append(requested.id)
    if general is not None and general.id not in plan_ids:
        plan_ids.append(general.id)
    for plan_id in plan_ids:
        for fac in ([facility_id, None] if facility_id is not None else [None]):
            row = await _price_row(session, service_id, plan_id, fac, on)
            if row is not None:
                return PriceQuote(
                    service_id=service_id, rate_plan_id=plan_id, facility_id=row.facility_id,
                    service_price_id=row.id, amount=money(row.price), effective_from=row.effective_from,
                    effective_to=row.effective_to,
                    fell_back_to_general=rate_plan_id is not None and plan_id != rate_plan_id,
                )
    return None


async def visit_plan_id(session: AsyncSession, patient_rate_plan_id: uuid.UUID | None) -> uuid.UUID | None:
    """Plan a new visit is priced under: the patient's active plan, else the default plan."""
    if patient_rate_plan_id is not None:
        plan = await session.get(RatePlan, patient_rate_plan_id)
        if plan is not None and plan.is_active:
            return plan.id
    general = await default_plan(session)
    return general.id if general else None


# ── legacy masters ────────────────────────────────────────────────────────────

async def _linked_service(session, *, doctor_id=None, lab_test_id=None) -> Service | None:
    column, value = (Service.doctor_id, doctor_id) if doctor_id is not None else (Service.lab_test_id, lab_test_id)
    return await session.scalar(select(Service).where(column == value))


async def consultation_fee(session: AsyncSession, doctor: Doctor, *, rate_plan_id: uuid.UUID | None,
                           facility_id: uuid.UUID | None, on: date) -> Decimal:
    service = await _linked_service(session, doctor_id=doctor.id)
    if service is not None:
        quote = await resolve_price(session, service.id, rate_plan_id=rate_plan_id, facility_id=facility_id, on=on)
        if quote is not None:
            return quote.amount
    return money(doctor.consultation_fee)


async def lab_test_price(session: AsyncSession, test: LabTestMaster, *, rate_plan_id: uuid.UUID | None,
                         facility_id: uuid.UUID | None, on: date) -> tuple[Decimal, uuid.UUID | None]:
    """Price of a lab test and the plan it came from (``None`` when read from the legacy column)."""
    service = await _linked_service(session, lab_test_id=test.id)
    if service is not None:
        quote = await resolve_price(session, service.id, rate_plan_id=rate_plan_id, facility_id=facility_id, on=on)
        if quote is not None:
            return quote.amount, quote.rate_plan_id
    return money(test.price), None


async def _ensure_service(session, *, doctor: Doctor | None = None, lab_test: LabTestMaster | None = None) -> Service:
    if doctor is not None:
        service = await _linked_service(session, doctor_id=doctor.id)
        if service is None:
            service = Service(code=f"CONS-{doctor.id.hex[:12].upper()}", category="consultation",
                              name=f"Consultation — {doctor.full_name}"[:200], doctor_id=doctor.id,
                              sac_hsn=DEFAULT_SAC, gst_rate=Decimal("0"), is_active=True)
            session.add(service)
        service.name = f"Consultation — {doctor.full_name}"[:200]
        service.is_active = bool(doctor.is_active)
    else:
        service = await _linked_service(session, lab_test_id=lab_test.id)
        if service is None:
            service = Service(code=f"LAB-{lab_test.code}"[:60], category="lab", name=lab_test.name,
                              lab_test_id=lab_test.id, sac_hsn=DEFAULT_SAC, gst_rate=Decimal("0"), is_active=True)
            session.add(service)
        service.name = lab_test.name
        service.is_active = bool(lab_test.is_active)
    await session.flush()
    return service


async def set_general_price(session: AsyncSession, service: Service, amount, *, on: date,
                            created_by: uuid.UUID | None = None) -> None:
    """Make ``amount`` the default-plan, all-facility price from ``on`` (earlier periods are kept)."""
    general = await default_plan(session)
    if general is not None:
        await change_price(session, service, amount, rate_plan_id=general.id, facility_id=None, on=on, created_by=created_by)


async def change_price(session: AsyncSession, service: Service, amount, *, rate_plan_id: uuid.UUID,
                       facility_id: uuid.UUID | None, on: date, created_by: uuid.UUID | None = None) -> ServicePrice:
    """Make ``amount`` the price from ``on``: the period in force ends the day before, and one planned for later stays.
    A price that starts on ``on`` already is corrected in place."""
    await session.execute(select(Service.id).where(Service.id == service.id).with_for_update())
    # Two changes at the same moment would both close the same period and leave two prices for one day.
    await session.execute(select(Service.id).where(Service.id == service.id).with_for_update())
    current = await _price_row(session, service.id, rate_plan_id, facility_id, on)
    amount = money(amount)
    if current is not None and current.price == amount:
        return current
    if current is not None and current.effective_from == on:
        current.price = amount
        await session.flush()
        return current
    end = None
    if current is not None:
        end = current.effective_to
        current.effective_to = on - timedelta(days=1)
    else:  # a later period may already be scheduled: stop the day before it
        later = await session.scalar(select(ServicePrice.effective_from).where(
            ServicePrice.service_id == service.id, ServicePrice.rate_plan_id == rate_plan_id,
            ServicePrice.facility_id.is_(None) if facility_id is None else ServicePrice.facility_id == facility_id,
            ServicePrice.effective_from > on,
        ).order_by(ServicePrice.effective_from).limit(1))
        end = later - timedelta(days=1) if later else None
    row = ServicePrice(service_id=service.id, rate_plan_id=rate_plan_id, facility_id=facility_id, price=amount,
                       effective_from=on, effective_to=end, created_by=created_by)
    session.add(row)
    await session.flush()
    return row


async def general_prices(session: AsyncSession, service_ids, on: date) -> dict[uuid.UUID, Decimal]:
    """Today's default-plan, all-facility price of each service that has one."""
    ids = list(service_ids)
    if not ids:
        return {}
    rows = await session.execute(select(ServicePrice.service_id, ServicePrice.price).join(
        RatePlan, RatePlan.id == ServicePrice.rate_plan_id).where(
        RatePlan.is_default.is_(True), ServicePrice.service_id.in_(ids), ServicePrice.facility_id.is_(None),
        ServicePrice.effective_from <= on, or_(ServicePrice.effective_to.is_(None), ServicePrice.effective_to >= on)))
    return {service_id: money(price) for service_id, price in rows.all()}


async def doctor_fees(session: AsyncSession, doctor_ids) -> dict[uuid.UUID, Decimal]:
    """HMS-R043: each doctor's fee today. A price planned on the price list reaches the doctor's record only here."""
    linked = dict((await session.execute(select(Service.id, Service.doctor_id).where(
        Service.doctor_id.in_(list(doctor_ids))))).all())
    if not linked:
        return {}
    prices = await general_prices(session, linked, await tenant_today(session))
    return {linked[service_id]: price for service_id, price in prices.items()}


async def prices_for(session: AsyncSession, services: list[Service], *, rate_plan_id: uuid.UUID | None,
                     facility_id: uuid.UUID | None, on: date) -> dict[uuid.UUID, Decimal]:
    """``resolve_price`` for many services in one query; services without a price are left out."""
    if not services:
        return {}
    general = await default_plan(session)
    plan = await session.get(RatePlan, rate_plan_id) if rate_plan_id is not None else None
    plans = [p.id for p in (plan if plan is not None and plan.is_active else None, general) if p is not None]
    if not plans:
        return {}
    rows = (await session.scalars(select(ServicePrice).where(
        ServicePrice.service_id.in_([s.id for s in services]), ServicePrice.rate_plan_id.in_(plans),
        or_(ServicePrice.facility_id.is_(None), ServicePrice.facility_id == facility_id),
        ServicePrice.effective_from <= on,
        or_(ServicePrice.effective_to.is_(None), ServicePrice.effective_to >= on)))).all()
    best: dict[uuid.UUID, tuple] = {}
    for row in rows:
        rank = (plans.index(row.rate_plan_id), row.facility_id is None)     # the order of ``resolve_price``
        if row.service_id not in best or rank < best[row.service_id][0]:
            best[row.service_id] = (rank, money(row.price))
    return {service_id: price for service_id, (_, price) in best.items()}


async def may_type_charges(session: AsyncSession, current_user: dict) -> bool:
    """HMS-R043: a charge that is not on the price list, or at another price, needs this right."""
    if user_roles.holds(current_user, "billing_officer", "hospital_admin"):
        return True
    return await hospital_settings.get_setting(session, hospital_settings.BILL_FREE_TEXT) == "counter"


async def sync_doctor_fee(session: AsyncSession, doctor: Doctor, *, on: date | None = None,
                          created_by: uuid.UUID | None = None, price_given: bool = True) -> None:
    """``price_given=False``: only the name or status changed. The fee column may be older than the price list."""
    service = await _ensure_service(session, doctor=doctor)
    if not price_given:
        return
    await set_general_price(session, service, doctor.consultation_fee, on=on or await tenant_today(session),
                            created_by=created_by)


async def sync_lab_test_price(session: AsyncSession, test: LabTestMaster, *, on: date | None = None,
                              created_by: uuid.UUID | None = None, price_given: bool = True) -> None:
    service = await _ensure_service(session, lab_test=test)
    if not price_given:
        return
    await set_general_price(session, service, test.price, on=on or await tenant_today(session),
                            created_by=created_by)


# ── price rows ────────────────────────────────────────────────────────────────

async def add_price(session: AsyncSession, service: Service, *, rate_plan_id: uuid.UUID,
                    facility_id: uuid.UUID | None, price, effective_from: date, effective_to: date | None,
                    created_by: uuid.UUID | None) -> ServicePrice:
    """Add a price period; refuses (409) one that overlaps an existing period for the same key.

    The service row is locked for the overlap check so two concurrent adds cannot both pass it.
    """
    if effective_to is not None and effective_to < effective_from:
        raise HTTPException(status_code=422, detail="effective_to is before effective_from")
    await session.execute(select(Service.id).where(Service.id == service.id).with_for_update())
    facility_clause = (ServicePrice.facility_id.is_(None) if facility_id is None
                       else ServicePrice.facility_id == facility_id)
    clash = await session.scalar(select(ServicePrice.id).where(
        ServicePrice.service_id == service.id,
        ServicePrice.rate_plan_id == rate_plan_id,
        facility_clause,
        or_(ServicePrice.effective_to.is_(None), ServicePrice.effective_to >= effective_from),
        true() if effective_to is None else ServicePrice.effective_from <= effective_to,
    ).limit(1))
    if clash is not None:
        raise HTTPException(status_code=409, detail="A price for this plan and facility already covers those dates")
    row = ServicePrice(service_id=service.id, rate_plan_id=rate_plan_id, facility_id=facility_id,
                       price=money(price), effective_from=effective_from, effective_to=effective_to,
                       created_by=created_by)
    session.add(row)
    await session.flush()
    return row


__all__ = [
    "PriceQuote", "add_price", "change_price", "consultation_fee", "doctor_fees", "general_prices", "may_type_charges",
    "prices_for", "default_plan", "lab_test_price", "money",
    "require_assignable_plan", "resolve_price", "set_general_price", "sync_doctor_fee", "sync_lab_test_price",
    "tenant_today", "visit_plan_id",
]
