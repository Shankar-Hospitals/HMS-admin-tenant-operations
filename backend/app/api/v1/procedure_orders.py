"""A-29: minor procedures — the doctor orders from the tariff; reception bills it only if the patient wants it."""
from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.procedure_order import ProcedureOrder
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit
from app.schemas.procedure_order import (
    ProcedureCancel, ProcedureDecline, ProcedureDone, ProcedureOption, ProcedureOrderCreate, ProcedureOrderRead, ProcedureQueueItem,
)
from app.services import procedure_orders as svc
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit
from app.services.tariff import resolve_price, tenant_today
from app.websocket.manager import ws_manager

router = APIRouter()

PERFORM_ROLES = ("nurse", "doctor", "hospital_admin")
BILLING_ROLES = ("receptionist", "billing_officer", "hospital_admin")
VIEW_ROLES = ("nurse", "doctor", "receptionist", "billing_officer", "hospital_admin")


def _err(exc: svc.ProcedureError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


async def _visit(session: AsyncSession, visit_id: uuid.UUID) -> Visit:
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    return visit


async def _assigned_doctor(session: AsyncSession, visit: Visit, current_user: dict) -> None:
    """Only the visit's own doctor orders or (as a doctor) performs and cancels."""
    if current_user.get("role") != "doctor":
        return
    doctor = await session.scalar(select(Doctor).where(Doctor.user_id == actor_id(current_user)))
    if doctor is None or doctor.id != visit.doctor_id:
        raise HTTPException(status_code=403, detail="This visit is not assigned to your doctor")


async def _broadcast(current_user: dict, order: ProcedureOrder, event: str) -> None:
    await ws_manager.broadcast(current_user.get("tenant_schema", "public"), "visit:update", {
        "event": event, "visit_id": str(order.visit_id), "procedure_order_id": str(order.id)})


@router.get("/options", response_model=List[ProcedureOption])
async def procedure_options(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role("doctor", "nurse", "hospital_admin"))):
    """Active tariff procedures with this visit's price."""
    visit = await _visit(session, visit_id)
    today = await tenant_today(session)
    services = (await session.execute(select(Service).where(Service.category == "procedure", Service.is_active)
                                      .order_by(Service.name))).scalars().all()
    out = []
    for service in services:
        quote = await resolve_price(session, service.id, rate_plan_id=visit.rate_plan_id,
                                    facility_id=visit.facility_id, on=today)
        out.append({"service_id": service.id, "code": service.code, "name": service.name,
                    "price": quote.amount if quote else None, "gst_rate": service.gst_rate})
    return out


@router.post("", response_model=ProcedureOrderRead, status_code=status.HTTP_201_CREATED)
async def create_procedure_order(payload: ProcedureOrderCreate, session: AsyncSession = Depends(get_session),
                                 current_user: dict = Depends(require_role("doctor"))):
    visit = await _visit(session, payload.visit_id)
    await _assigned_doctor(session, visit, current_user)
    try:
        order = await svc.order_procedure(session, visit, service_id=payload.service_id, qty=payload.qty,
                                          notes=payload.notes, ordered_by=actor_id(current_user))
    except svc.ProcedureError as exc:
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="CREATE", resource_type="procedure_order",
                 resource_id=order.id, patient_id=order.patient_id, visit_id=order.visit_id,
                 new_value={"service": order.service_name, "qty": str(order.qty),
                            "unit_price": str(order.unit_price), "status": order.status})
    await session.commit()
    await _broadcast(current_user, order, "procedure_ordered")
    return order


@router.get("/visit/{visit_id}", response_model=List[ProcedureOrderRead])
async def visit_procedures(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role(*VIEW_ROLES))):
    await _visit(session, visit_id)
    orders = (await session.execute(select(ProcedureOrder).where(ProcedureOrder.visit_id == visit_id)
                                    .order_by(ProcedureOrder.ordered_at))).scalars().all()
    return [{**ProcedureOrderRead.model_validate(o).model_dump(), "paid": await svc.is_paid(session, o)}
            for o in orders]


@router.get("/pending", response_model=List[ProcedureQueueItem])
async def pending_procedures(queue: str = "nurse", facility_id: Optional[uuid.UUID] = None,
                             session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role("nurse", *BILLING_ROLES))):
    """``queue=nurse``: ordered, not yet done. ``queue=billing``: not billed or declined yet (reception). Oldest
    first."""
    if queue not in ("nurse", "billing"):
        raise HTTPException(status_code=422, detail="queue must be nurse or billing")
    stmt = (select(ProcedureOrder, Patient.uhid, Patient.first_name, Patient.last_name)
            .join(Visit, Visit.id == ProcedureOrder.visit_id).join(Patient, Patient.id == ProcedureOrder.patient_id)
            .order_by(ProcedureOrder.ordered_at))
    if queue == "nurse":
        stmt = stmt.where(ProcedureOrder.status == "ORDERED")
    else:
        stmt = stmt.where(ProcedureOrder.billing_status == "UNBILLED", ProcedureOrder.status != "CANCELLED")
    if facility_id is not None:
        stmt = stmt.where(Visit.facility_id == facility_id)
    rows = (await session.execute(stmt)).all()
    return [{**ProcedureOrderRead.model_validate(o).model_dump(), "paid": await svc.is_paid(session, o), "uhid": uhid,
             "patient_name": " ".join(p for p in (first, last) if p)} for o, uhid, first, last in rows]


@router.post("/{order_id}/bill", response_model=ProcedureOrderRead)
async def bill_procedure(order_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role(*BILLING_ROLES))):
    """Reception: the patient wants the procedure — add it to the visit bill."""
    try:
        order = await svc.locked_order(session, order_id)
        invoice, line = await svc.bill(session, order, billed_by=actor_id(current_user))
    except svc.ProcedureError as exc:
        await session.rollback()
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="procedure_order",
                 resource_id=order.id, patient_id=order.patient_id, visit_id=order.visit_id,
                 old_value={"billing_status": "UNBILLED"},
                 new_value={"billing_status": "BILLED", "invoice_id": str(invoice.id), "line_total": str(line.total),
                            "bill_total": str(invoice.total)})
    await session.commit()
    await _broadcast(current_user, order, "procedure_billed")
    return order


@router.post("/{order_id}/decline", response_model=ProcedureOrderRead)
async def decline_procedure(order_id: uuid.UUID, payload: ProcedureDecline,
                            session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role(*BILLING_ROLES))):
    """Reception: the patient does not want it. Never billed; an order not yet done is cancelled."""
    try:
        order = await svc.locked_order(session, order_id)
        await svc.decline(session, order, by=actor_id(current_user), reason=payload.reason)
    except svc.ProcedureError as exc:
        await session.rollback()
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="procedure_order",
                 resource_id=order.id, patient_id=order.patient_id, visit_id=order.visit_id,
                 old_value={"billing_status": "UNBILLED"},
                 new_value={"billing_status": "DECLINED", "status": order.status}, reason=payload.reason)
    await session.commit()
    await _broadcast(current_user, order, "procedure_declined")
    return order


@router.post("/{order_id}/done", response_model=ProcedureOrderRead)
async def mark_procedure_done(order_id: uuid.UUID, payload: ProcedureDone, session: AsyncSession = Depends(get_session),
                              current_user: dict = Depends(require_role(*PERFORM_ROLES))):
    try:
        order = await svc.locked_order(session, order_id)
        await _assigned_doctor(session, await _visit(session, order.visit_id), current_user)
        await svc.mark_done(session, order, performed_by=actor_id(current_user), notes=payload.notes,
                            urgent=payload.urgent, urgent_reason=payload.urgent_reason)
    except svc.ProcedureError as exc:
        await session.rollback()
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="procedure_order",
                 resource_id=order.id, patient_id=order.patient_id, visit_id=order.visit_id,
                 old_value={"status": "ORDERED"}, new_value={"status": "DONE", "billing_status": order.billing_status,
                                                           "urgent": order.urgent},
                 reason=order.urgent_reason)
    await session.commit()
    await _broadcast(current_user, order, "procedure_done")
    return order


@router.post("/{order_id}/cancel", response_model=ProcedureOrderRead)
async def cancel_procedure(order_id: uuid.UUID, payload: ProcedureCancel, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role(*PERFORM_ROLES))):
    try:
        order = await svc.locked_order(session, order_id)
        await _assigned_doctor(session, await _visit(session, order.visit_id), current_user)
        await svc.cancel(session, order, cancelled_by=actor_id(current_user), reason=payload.reason)
    except svc.ProcedureError as exc:
        await session.rollback()
        raise _err(exc) from exc
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="procedure_order",
                 resource_id=order.id, patient_id=order.patient_id, visit_id=order.visit_id,
                 old_value={"status": "ORDERED"}, new_value={"status": "CANCELLED"}, reason=payload.reason)
    await session.commit()
    await _broadcast(current_user, order, "procedure_cancelled")
    return order
