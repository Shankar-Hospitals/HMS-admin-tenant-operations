from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core import roles as user_roles
from app.db.engine import tenant_schema_var
from app.models.tenant.facility import Facility
from app.models.tenant.invoice import Invoice
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.patient_route import PatientRoute, PatientRouteConfiguration, PatientRouteEvent, PatientRouteStep
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.prescription import Prescription
from app.schemas.patient_route import WaitingTimes
from app.services.audit_service import record_audit

TERMINAL_STEP_STATES = {"COMPLETED", "NOT_PRESENTED", "DECLINED", "EXTERNAL_PURCHASE_CONFIRMED", "EXTERNAL_LAB_CONFIRMED", "CANCELLED"}
ARRIVAL_ROLES = {"receptionist", "nurse", "hospital_admin"}
ARRIVED_STEP_STATES = {"PRESENTED", "PRESENTED_LATE", "IN_SERVICE"}
# Steps finished by the department's own work (HMS-R007), never by hand.
OWNED_DESTINATIONS = {
    "PHARMACY": "when the pharmacy has dispensed the medicine",
    "LAB": "when the lab has verified the results",
    "BILLING": "when the bill is paid",
}
DEFAULT_WAIT_MINUTES = 30
DESTINATION_ROLES = {"PHARMACY": "pharmacist", "LAB": "lab_technician", "BILLING": "billing_officer"}


def _actor(current_user: dict) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(current_user.get("sub")))
    except (TypeError, ValueError):
        return None


def _facility(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(str(current_user["facility_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=403, detail="Facility context is required") from exc


def _assert_facility(route: PatientRoute, current_user: dict) -> uuid.UUID:
    facility_id = _facility(current_user)
    if route.facility_id is None or route.facility_id != facility_id:
        raise HTTPException(status_code=404, detail="Route not found")
    return facility_id


def authorize_destination(current_user: dict, destination: str, *, operation: str) -> None:
    if operation in {"present", "decline", "external", "cancel"} and user_roles.acts_as(current_user, *ARRIVAL_ROLES):
        return
    if operation in {"present", "start", "complete"} and user_roles.acts_as(current_user, DESTINATION_ROLES.get(destination)):
        return
    raise HTTPException(status_code=403, detail="You are not authorized for this route destination")


def allowed_actions(roles: list[str], destination: str, status: str) -> list[str]:
    """The buttons to offer (HMS-R008): exactly what ``present``, ``start`` and ``complete`` accept
    from someone with these roles."""
    operation = {"AWAITING_PATIENT": "present", "NOT_PRESENTED": "present", "PRESENTED": "start", "PRESENTED_LATE": "start",
                 "IN_SERVICE": "complete"}.get(status)
    if operation is None or (operation == "complete" and destination in OWNED_DESTINATIONS):
        return []
    try:
        authorize_destination({"role": roles[0], user_roles.HELD: roles}, destination, operation=operation)
    except HTTPException:
        return []
    return [operation]


def _event(session: AsyncSession, route: PatientRoute, step: PatientRouteStep | None, event_type: str, previous: str | None, new: str, current_user: dict, *, reason: str | None = None, channel: str | None = None) -> None:
    session.add(PatientRouteEvent(
        id=uuid.uuid4(), route_id=route.id, step_id=step.id if step else None,
        event_type=event_type, previous_state=previous, new_state=new,
        actor_user_id=_actor(current_user), reason=reason, channel=channel,
        metadata_json={"tenant_schema": tenant_schema_var.get()},
    ))


def _tenant(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(str(current_user["tenant_id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(status_code=403, detail="Tenant context is required") from exc


async def _window_rows(session: AsyncSession, tenant_id: uuid.UUID, facility_id: uuid.UUID) -> dict[tuple[bool, str | None], PatientRouteConfiguration]:
    """The waiting times that count for a branch, by (set for the branch, department)."""
    rows = (await session.execute(select(PatientRouteConfiguration).where(
        PatientRouteConfiguration.tenant_id == tenant_id,
        or_(PatientRouteConfiguration.facility_id == facility_id, PatientRouteConfiguration.facility_id.is_(None))))).scalars().all()
    return {(row.facility_id is not None, row.destination): row for row in rows}


def _times(rows: dict[tuple[bool, str | None], PatientRouteConfiguration]) -> WaitingTimes:
    """The department's own time in this branch, then the branch's, then the hospital's, then 30 minutes (HMS-R051)."""
    general = rows.get((True, None)) or rows.get((False, None))
    own = {name.lower(): rows[(True, name)].presentation_window_minutes for name in OWNED_DESTINATIONS if (True, name) in rows}
    return WaitingTimes.model_construct(**{"minutes": general.presentation_window_minutes if general else DEFAULT_WAIT_MINUTES,
                                           **{name.lower(): None for name in OWNED_DESTINATIONS}, **own})


async def waiting_times(session: AsyncSession, current_user: dict, facility_id: uuid.UUID) -> WaitingTimes:
    return _times(await _window_rows(session, _tenant(current_user), facility_id))


async def save_waiting_times(session: AsyncSession, current_user: dict, facility_id: uuid.UUID, wanted: WaitingTimes) -> WaitingTimes:
    """Set them for one branch. Patients already on their way keep the time they were given."""
    tenant_id = _tenant(current_user)
    if await session.scalar(select(Facility.id).where(Facility.id == facility_id).with_for_update()) is None:     # one admin at a time
        raise HTTPException(status_code=404, detail="Facility not found")
    rows = await _window_rows(session, tenant_id, facility_id)
    before = _times(rows)
    if wanted == before:
        return before
    changes: dict[str | None, int | None] = {name: getattr(wanted, name.lower()) for name in OWNED_DESTINATIONS}
    if wanted.minutes != before.minutes:
        changes[None] = wanted.minutes
    for destination, minutes in changes.items():
        row = rows.get((True, destination))
        if minutes is None:
            if row is not None:
                await session.delete(row)
        elif row is not None:
            row.presentation_window_minutes = minutes
        else:
            session.add(PatientRouteConfiguration(id=uuid.uuid4(), tenant_id=tenant_id, facility_id=facility_id,
                                                  destination=destination, presentation_window_minutes=minutes))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="waiting_times", resource_id=facility_id,
                 old_value=before.model_dump(), new_value=wanted.model_dump())
    await session.flush()
    return wanted


async def _aggregate_route(session: AsyncSession, route: PatientRoute, current_user: dict) -> None:
    steps = (await session.execute(select(PatientRouteStep).where(PatientRouteStep.route_id == route.id))).scalars().all()
    if not steps:
        return
    previous = route.status
    if all(step.status == "COMPLETED" for step in steps):
        route.status = "COMPLETED"
        route.completed_at = route.completed_at or datetime.now(timezone.utc)
    elif all(step.status in TERMINAL_STEP_STATES for step in steps):
        route.status = "TERMINAL"
        route.completed_at = None
    elif any(step.status in {"PRESENTED", "PRESENTED_LATE", "IN_SERVICE", "COMPLETED"} for step in steps):
        route.status = "IN_PROGRESS"
        route.completed_at = None
    else:
        route.status = "AWAITING_PATIENT"
        route.completed_at = None
    if previous != route.status:
        route.version += 1
        _event(session, route, None, "ROUTE_AGGREGATE_CHANGED", previous, route.status, current_user)


async def ensure_route(session: AsyncSession, visit, consultation, current_user: dict, *, now: datetime | None = None) -> PatientRoute:
    now = now or datetime.now(timezone.utc)
    route = (await session.execute(select(PatientRoute).where(PatientRoute.visit_id == visit.id).with_for_update())).scalar_one_or_none()
    if route:
        return route
    if visit.facility_id is None:
        raise HTTPException(status_code=409, detail="Visit facility provenance is required for routing")
    facility_id = _facility(current_user)
    if facility_id != visit.facility_id:
        raise HTTPException(status_code=404, detail="Visit not found")
    waits = await waiting_times(session, current_user, visit.facility_id)
    route = PatientRoute(id=uuid.uuid4(), visit_id=visit.id, consultation_id=consultation.id if consultation else None, patient_id=visit.patient_id, uhid=visit.uhid, facility_id=visit.facility_id, status="AWAITING_PATIENT", version=1)
    session.add(route)
    await session.flush()

    prescription = (await session.execute(select(Prescription).options(selectinload(Prescription.items)).where(Prescription.visit_id == visit.id).with_for_update())).scalar_one_or_none()
    lab_orders = (await session.execute(select(LabOrder).where(LabOrder.visit_id == visit.id, LabOrder.facility_id == visit.facility_id).with_for_update())).scalars().all()
    eligible_labs = [order for order in lab_orders if order.status not in {"completed", "rejected", "cancelled"} and order.tests]
    invoice = await session.scalar(select(Invoice).where(Invoice.visit_id == visit.id).order_by(
        (Invoice.status.in_(("draft", "pending", "partially_paid")) & (Invoice.total > Invoice.paid_amount)).desc(),    # HMS-R044: a visit can have two bills
        Invoice.created_at.desc()).limit(1).with_for_update())
    sources: list[tuple[str, str | None, uuid.UUID | None, list[uuid.UUID] | None]] = []
    if prescription and (prescription.items or prescription.medicines):
        sources.append(("PHARMACY", "prescription", prescription.id, None))
    if eligible_labs:
        sources.append(("LAB", "lab_order", eligible_labs[0].id, [order.id for order in eligible_labs]))
    if invoice and invoice.status in {"draft", "pending", "partially_paid"} and float(invoice.total or 0) > float(invoice.paid_amount or 0):
        sources.append(("BILLING", "invoice", invoice.id, None))
    if not sources:
        sources.append(("EXIT", None, None, None))
    for destination, source_type, source_id, source_ids in sources:
        minutes = getattr(waits, destination.lower(), None) or waits.minutes
        step = PatientRouteStep(id=uuid.uuid4(), route_id=route.id, visit_id=visit.id, destination=destination, source_type=source_type, source_record_id=source_id, source_record_ids=[str(item) for item in source_ids] if source_ids else None, status="AWAITING_PATIENT", presentation_deadline_at=now + timedelta(minutes=minutes))
        session.add(step)
        await session.flush()
        _event(session, route, step, "STEP_CREATED", None, step.status, current_user)
    _event(session, route, None, "ROUTE_CREATED", None, route.status, current_user)
    record_audit(session, current_user=current_user, action="CREATE", resource_type="patient_route", resource_id=route.id, patient_id=visit.patient_id, visit_id=visit.id, new_value={"status": route.status, "destinations": [item[0] for item in sources]})
    return route


async def _lock_route(session: AsyncSession, route_id: uuid.UUID, *, skip_locked: bool = False) -> PatientRoute | None:
    return await session.scalar(select(PatientRoute).where(PatientRoute.id == route_id)
                                .with_for_update(skip_locked=skip_locked).execution_options(populate_existing=True))


async def _lock_step(session: AsyncSession, step_id: uuid.UUID) -> PatientRouteStep | None:
    return await session.scalar(select(PatientRouteStep).where(PatientRouteStep.id == step_id)
                                .with_for_update().execution_options(populate_existing=True))


async def _load_step_route(session: AsyncSession, step_id: uuid.UUID, current_user: dict) -> tuple[PatientRouteStep, PatientRoute]:
    """Lock a step for a change. Lock order everywhere (HMS-R007): the department's order or bill, the route, the step."""
    route_id = await session.scalar(select(PatientRouteStep.route_id).where(PatientRouteStep.id == step_id))
    if route_id is None:
        raise HTTPException(status_code=404, detail="Route step not found")
    route = await _lock_route(session, route_id)
    if not route:
        raise HTTPException(status_code=404, detail="Route not found")
    _assert_facility(route, current_user)
    step = await _lock_step(session, step_id)
    if not step:
        raise HTTPException(status_code=404, detail="Route step not found")
    return step, route


def _lab_order_ids(step: PatientRouteStep) -> list[uuid.UUID]:
    return [uuid.UUID(str(item)) for item in (step.source_record_ids or ([step.source_record_id] if step.source_record_id else []))]


async def _revalidate_sources(session: AsyncSession, step: PatientRouteStep, route: PatientRoute) -> tuple[Prescription | None, list[LabOrder], Invoice | None]:
    if step.destination == "PHARMACY":
        prescription = await session.scalar(select(Prescription).where(Prescription.id == step.source_record_id, Prescription.visit_id == route.visit_id, Prescription.status == "finalized").with_for_update(key_share=True))   # a dispense being started refers to it
        if not prescription:
            raise HTTPException(status_code=409, detail="Prescription is no longer eligible for routing")
        return prescription, [], None
    if step.destination == "LAB":
        orders = (await session.execute(select(LabOrder).where(LabOrder.id.in_(_lab_order_ids(step)), LabOrder.visit_id == route.visit_id, LabOrder.facility_id == route.facility_id).order_by(LabOrder.id).with_for_update())).scalars().all()
        eligible = [order for order in orders if order.status not in {"completed", "rejected", "cancelled"} and order.tests]
        if not eligible:
            raise HTTPException(status_code=409, detail="No eligible Lab order remains for routing")
        return None, eligible, None
    if step.destination == "BILLING":
        invoice = await session.scalar(select(Invoice).where(Invoice.id == step.source_record_id, Invoice.visit_id == route.visit_id).with_for_update())
        if not invoice or invoice.status not in {"draft", "pending", "partially_paid"} or float(invoice.total or 0) <= float(invoice.paid_amount or 0):
            raise HTTPException(status_code=409, detail="Invoice is no longer eligible for routing")
        return None, [], invoice
    return None, [], None


def _mark_arrived(session: AsyncSession, route: PatientRoute, step: PatientRouteStep, current_user: dict, *, channel: str, now: datetime) -> None:
    previous = step.status
    late = previous == "NOT_PRESENTED"
    step.status = "PRESENTED_LATE" if late else "PRESENTED"
    if late:
        step.late_presentation = True
        step.reopened_at = now
        step.reopened_by_user_id = _actor(current_user)
    step.presented_at = step.presented_at or now
    step.presented_by_user_id = step.presented_by_user_id or _actor(current_user)
    step.presentation_channel = channel
    step.version += 1
    _event(session, route, step, "PRESENTED", previous, step.status, current_user, channel=channel)


def _check_can_present(step: PatientRouteStep) -> bool:
    """True when the patient still has to arrive, False when they already did."""
    if step.status in ARRIVED_STEP_STATES:
        return False
    if step.status in TERMINAL_STEP_STATES and step.status != "NOT_PRESENTED":
        raise HTTPException(status_code=409, detail=f"Route step is already {step.status}")
    return True


async def present_step(session: AsyncSession, step_id: uuid.UUID, current_user: dict, *, channel: str, now: datetime | None = None) -> PatientRouteStep:
    now = now or datetime.now(timezone.utc)
    step = await session.get(PatientRouteStep, step_id)
    if not step:
        raise HTTPException(status_code=404, detail="Route step not found")
    route = await session.get(PatientRoute, step.route_id)
    if not route:
        raise HTTPException(status_code=404, detail="Route not found")
    _assert_facility(route, current_user)
    authorize_destination(current_user, step.destination, operation="present")
    if not _check_can_present(step):
        return step

    # The orders are locked before the route, as the departments do.
    prescription, orders, _ = await _revalidate_sources(session, step, route)
    queue = None
    if prescription is not None:
        queue = await session.scalar(select(PharmacyQueue).where(PharmacyQueue.prescription_id == prescription.id).with_for_update())
    step, route = await _load_step_route(session, step_id, current_user)
    if not _check_can_present(step):      # someone else confirmed it meanwhile
        return step

    _mark_arrived(session, route, step, current_user, channel=channel, now=now)
    if prescription is not None and queue is None:
        session.add(PharmacyQueue(id=uuid.uuid4(), prescription_id=prescription.id, uhid=route.uhid, status="pending"))
    for order in orders:
        if order.status == "ordered":
            order.status = "sample_pending"
    await _aggregate_route(session, route, current_user)
    return step


# ── The department's own work moves the step (HMS-R007) ───────────────────────

LAB_WORKING = {"sample_collected", "processing", "result_ready"}
LAB_DONE = {"verified", "completed"}
INVOICE_DONE = {"paid", "refunded"}


def _lab_progress(statuses: set[str]) -> str:
    if statuses and not statuses - {"cancelled"}:
        return "ENDED"      # HMS-R070: the patient declined every test
    statuses = statuses - {"cancelled"}
    if statuses and statuses <= LAB_DONE:
        return "DONE"
    return "WORKING" if statuses & (LAB_WORKING | LAB_DONE) else "OPEN"   # a rejected sample is taken again


def _bill_progress(status: str) -> str:
    if status in INVOICE_DONE:
        return "DONE"
    return {"partially_paid": "WORKING", "cancelled": "ENDED"}.get(status, "OPEN")


PHARMACY_PROGRESS = {"dispensing": "WORKING", "partially_dispensed": "WORKING", "dispensed": "DONE", "cancelled": "ENDED"}


async def _follow(session: AsyncSession, step_id: uuid.UUID, progress: str, current_user: dict | None) -> None:
    """Move a step to where its order or bill now stands. Calling it again changes nothing."""
    user = current_user or {}
    route_id = await session.scalar(select(PatientRouteStep.route_id).where(PatientRouteStep.id == step_id))
    route = await _lock_route(session, route_id)
    step = await _lock_step(session, step_id)
    now = datetime.now(timezone.utc)

    if progress == "ENDED":
        if step.status in TERMINAL_STEP_STATES:
            return
        target = "CANCELLED"
        step.outcome_reason = "Order or bill cancelled by the department"
    elif progress == "OPEN":
        if step.status != "COMPLETED":
            return
        target = "IN_SERVICE"      # e.g. a charge added to a paid bill
    else:
        target = "COMPLETED" if progress == "DONE" else "IN_SERVICE"
    if step.status == target:
        return

    # Work on the order shows that the patient came, even if nobody confirmed it. A bill can be paid from anywhere.
    paid = step.destination == "BILLING" and progress == "DONE"
    if target in {"IN_SERVICE", "COMPLETED"} and step.status not in ARRIVED_STEP_STATES | {"COMPLETED"} and not paid:
        _mark_arrived(session, route, step, user, channel="DEPARTMENT", now=now)
    previous = step.status
    step.status = target
    if target == "IN_SERVICE":
        step.service_started_at = step.service_started_at or now
        step.completed_at = None
    elif target == "COMPLETED":
        step.completed_at = now
    step.version += 1
    _event(session, route, step, "DEPARTMENT_UPDATE", previous, target, user, reason=step.outcome_reason if target == "CANCELLED" else None)
    await _aggregate_route(session, route, user)


async def follow_pharmacy(session: AsyncSession, queue: PharmacyQueue, current_user: dict | None = None) -> None:
    """Call after a pharmacy order changes, in the same transaction and with the order locked."""
    step_id = await session.scalar(select(PatientRouteStep.id).where(
        PatientRouteStep.visit_id == select(Prescription.visit_id).where(Prescription.id == queue.prescription_id).scalar_subquery(),
        PatientRouteStep.destination == "PHARMACY", PatientRouteStep.source_record_id == queue.prescription_id))
    if step_id is not None:
        await _follow(session, step_id, PHARMACY_PROGRESS.get(queue.status, "OPEN"), current_user)


async def follow_lab(session: AsyncSession, order: LabOrder, current_user: dict | None = None) -> None:
    """Call after a lab order changes. The step is done when every order it stands for is verified."""
    step = await session.scalar(select(PatientRouteStep).where(
        PatientRouteStep.destination == "LAB", PatientRouteStep.visit_id == order.visit_id))
    if step is None or order.id not in _lab_order_ids(step):
        return
    await session.flush()
    await _lock_route(session, step.route_id)     # two orders finishing together: the second sees the first
    statuses = set((await session.execute(select(LabOrder.status).where(LabOrder.id.in_(_lab_order_ids(step))))).scalars().all())
    await _follow(session, step.id, _lab_progress(statuses), current_user)


async def follow_bill(session: AsyncSession, invoice: Invoice, current_user: dict | None = None) -> None:
    """Call after a bill is paid, cancelled or gets new charges."""
    step_id = await session.scalar(select(PatientRouteStep.id).where(
        PatientRouteStep.visit_id == invoice.visit_id,
        PatientRouteStep.destination == "BILLING", PatientRouteStep.source_record_id == invoice.id))
    if step_id is not None:
        await _follow(session, step_id, _bill_progress(invoice.status), current_user)


async def transition_service_step(session: AsyncSession, step_id: uuid.UUID, target: str, current_user: dict, *, reason: str | None = None) -> PatientRouteStep:
    step, route = await _load_step_route(session, step_id, current_user)
    authorize_destination(current_user, step.destination, operation="start" if target == "IN_SERVICE" else "complete")
    if target == "COMPLETED" and step.destination in OWNED_DESTINATIONS:
        raise HTTPException(status_code=409, detail=f"This step completes by itself {OWNED_DESTINATIONS[step.destination]}")
    allowed = {"PRESENTED": {"IN_SERVICE"}, "PRESENTED_LATE": {"IN_SERVICE"}, "IN_SERVICE": {"COMPLETED"}}
    if target not in allowed.get(step.status, set()):
        if target == step.status:
            return step
        raise HTTPException(status_code=409, detail=f"Cannot transition route step from {step.status} to {target}")
    previous = step.status
    now = datetime.now(timezone.utc)
    step.status = target
    if target == "IN_SERVICE":
        step.service_started_at = step.service_started_at or now
    else:
        step.completed_at = step.completed_at or now
    step.version += 1
    _event(session, route, step, "SERVICE_TRANSITION", previous, target, current_user, reason=reason)
    await _aggregate_route(session, route, current_user)
    return step


async def record_outcome(session: AsyncSession, step_id: uuid.UUID, target: str, current_user: dict, *, reason: str, channel: str) -> PatientRouteStep:
    if not reason.strip():
        raise HTTPException(status_code=422, detail="A reason is required")
    step, route = await _load_step_route(session, step_id, current_user)
    authorize_destination(current_user, step.destination, operation="external" if target.startswith("EXTERNAL_") else "cancel" if target == "CANCELLED" else "decline")
    if step.status == target:
        return step
    if step.status not in {"AWAITING_PATIENT", "NOT_PRESENTED", "PRESENTED", "PRESENTED_LATE"}:
        raise HTTPException(status_code=409, detail=f"Cannot transition route step from {step.status} to {target}")
    previous = step.status
    step.status = target
    step.outcome_reason = reason.strip()
    step.version += 1
    _event(session, route, step, "OUTCOME_RECORDED", previous, target, current_user, reason=step.outcome_reason, channel=channel)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="patient_route_step", resource_id=step.id, patient_id=route.patient_id, visit_id=route.visit_id, old_value={"status": previous}, new_value={"status": target}, reason=step.outcome_reason)
    await _aggregate_route(session, route, current_user)
    return step


async def expire_steps(session: AsyncSession, current_user: dict, *, facility_id: uuid.UUID | None = None, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    stmt = select(PatientRouteStep.id, PatientRouteStep.route_id).where(PatientRouteStep.status == "AWAITING_PATIENT", PatientRouteStep.presentation_deadline_at <= now)
    if facility_id is not None:
        stmt = stmt.join(PatientRoute, PatientRoute.id == PatientRouteStep.route_id).where(PatientRoute.facility_id == facility_id)
    count = 0
    for step_id, route_id in (await session.execute(stmt.order_by(PatientRouteStep.route_id))).all():
        route = await _lock_route(session, route_id, skip_locked=True)     # busy: the next run looks again
        if route is None:
            continue
        step = await _lock_step(session, step_id)
        if step is None or step.status != "AWAITING_PATIENT":
            continue
        step.status = "NOT_PRESENTED"
        step.not_presented_at = now
        step.version += 1
        _event(session, route, step, "EXPIRED", "AWAITING_PATIENT", "NOT_PRESENTED", current_user)
        await _aggregate_route(session, route, current_user)
        count += 1
    return count
