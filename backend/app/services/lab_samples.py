"""HMS-R018: samples of a lab order, and who may verify its results.

Callers hold the order's row lock, so two people cannot take or reject the same sample at once. The order's own columns
are set before any query, so it is written once: PostgreSQL checks the visit's foreign key again on a second write, which
would deadlock with the doctor saving the prescription (visit locked first, then its lab orders).
"""
from __future__ import annotations

import uuid
from datetime import datetime, time, timezone
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.lab_result_correction import LabResultCorrection
from app.models.tenant.lab_sample import LabSample
from app.models.tenant.patient_route import PatientRouteStep
from app.services import hospital_settings
from app.services.doctor_availability_service import tenant_timezone

SETTINGS_KEY = "lab_verification"
DEFAULT_SETTINGS = {"second_person": False, "alone_from": None, "alone_to": None}


async def of_orders(session: AsyncSession, order_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[LabSample]]:
    """Every sample of each order, first to last."""
    found: dict[uuid.UUID, list[LabSample]] = {}
    for sample in (await session.scalars(select(LabSample).where(LabSample.lab_order_id.in_(list(order_ids)))
                                         .order_by(LabSample.attempt))).all():
        found.setdefault(sample.lab_order_id, []).append(sample)
    return found


async def collect(session: AsyncSession, order: LabOrder, *, by: uuid.UUID, now: datetime) -> LabSample:
    order.sample_collected_at = now
    earlier = (await of_orders(session, [order.id])).get(order.id, [])
    last = earlier[-1] if earlier else None
    sample = LabSample(id=uuid.uuid4(), lab_order_id=order.id, attempt=last.attempt + 1 if last else 1,
                       replaces_sample_id=last.id if last else None, collected_at=now, collected_by_user_id=by)
    session.add(sample)
    await session.flush()
    return sample


async def reject(session: AsyncSession, order: LabOrder, *, reason: str, by: uuid.UUID, now: datetime) -> LabSample:
    """Mark the order's sample as rejected. The order then has no sample until a new one is taken."""
    collected_at, order.sample_collected_at, order.processing_started_at = order.sample_collected_at, None, None
    earlier = (await of_orders(session, [order.id])).get(order.id, [])
    sample = earlier[-1] if earlier and earlier[-1].rejected_at is None else None
    if sample is None:                                     # taken before samples were recorded
        last = earlier[-1] if earlier else None
        sample = LabSample(id=uuid.uuid4(), lab_order_id=order.id, attempt=last.attempt + 1 if last else 1,
                           replaces_sample_id=last.id if last else None, collected_at=collected_at)
        session.add(sample)
    sample.rejected_at, sample.rejected_by_user_id, sample.rejection_reason = now, by, reason
    await session.flush()
    return sample


async def arrivals(session: AsyncSession, orders: Iterable[LabOrder]) -> dict[uuid.UUID, PatientRouteStep]:
    """The lab step of each order's visit. None yet while the patient is still with the doctor."""
    orders = list(orders)
    steps = {step.visit_id: step for step in (await session.scalars(select(PatientRouteStep).where(
        PatientRouteStep.destination == "LAB", PatientRouteStep.visit_id.in_({o.visit_id for o in orders})))).all()}
    return {o.id: steps[o.visit_id] for o in orders
            if o.visit_id in steps and str(o.id) in map(str, steps[o.visit_id].source_record_ids or [steps[o.visit_id].source_record_id])}


# ── Who may verify ───────────────────────────────────────────────────────────

async def get_settings(session: AsyncSession) -> dict:
    return {**DEFAULT_SETTINGS, **(await hospital_settings.get_setting(session, SETTINGS_KEY) or {})}


def _may_be_alone(settings: dict, local: time) -> bool:
    if not settings["alone_from"] or not settings["alone_to"]:
        return False
    start, end = time.fromisoformat(settings["alone_from"]), time.fromisoformat(settings["alone_to"])
    return start <= local < end if start < end else local >= start or local < end


async def require_second_person(session: AsyncSession, result: LabResult | LabResultCorrection, current_user: dict, *, now: datetime | None = None) -> None:
    """403 when the hospital wants another person to verify, and this one typed the results."""
    typed_by = result.entered_by_user_id if isinstance(result, LabResultCorrection) else result.reported_by_user_id
    if str(typed_by) != str(current_user["sub"]):
        return
    settings = await get_settings(session)
    if not settings["second_person"]:
        return
    _, zone = await tenant_timezone(session, current_user.get("tenant_schema"))
    if not _may_be_alone(settings, (now or datetime.now(timezone.utc)).astimezone(zone).time()):
        raise HTTPException(status_code=403, detail="You entered these results, so another person must verify them")
