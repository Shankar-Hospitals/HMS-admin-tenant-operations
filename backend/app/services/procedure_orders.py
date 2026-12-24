"""A-29: minor procedures ordered in OPD and billed through the tariff.

* The assigned doctor orders a tariff service of category ``procedure`` for the visit. The price is resolved from
  the visit's rate plan (falling back to the general plan) on the day of ordering and snapshotted on the order;
  a procedure with no price on either plan cannot be ordered.
* **Ordering adds no charge** (decision 24 Dec). The patient goes to reception: if they want the procedure,
  reception bills it, adding one line to the visit's consolidated bill (the snapshotted price, the service's GST
  rate and SAC, ``source = 'procedure'``, ``source_ref`` = the order id). If they do not, reception marks it
  declined, or the patient simply leaves and nothing is billed. The order row is locked and the line is unique per
  bill and ref, so an order is never billed twice. A paid bill reopens with the new balance.
* Billing (UNBILLED → BILLED | DECLINED) is separate from the clinical status (ORDERED → DONE | CANCELLED).
  Marking it done adds no charge. It needs the procedure billed and the visit bill paid, unless staff mark it
  urgent with a reason (decision 24 Dec): then it is done first and reception bills it later. A billed order cannot
  be cancelled or declined here (money back goes through a credit note); a cancelled order cannot be billed; a done
  order cannot be declined.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.invoice import Invoice, InvoiceLine
from app.models.tenant.patient import Patient
from app.models.tenant.procedure_order import ProcedureOrder
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit, VisitStatus
from app.services.invoice_lines import LineInput, add_lines, d, open_visit_bill, visit_has_line
from app.services.tariff import DEFAULT_SAC, resolve_price, tenant_today

PROCEDURE_SOURCE = "procedure"


class ProcedureError(ValueError):
    status_code = 409


class ProcedureInvalid(ProcedureError):
    status_code = 422


async def order_procedure(session: AsyncSession, visit: Visit, *, service_id: uuid.UUID, qty, notes: str | None,
                          ordered_by: uuid.UUID) -> ProcedureOrder:
    if visit.status in (VisitStatus.CANCELLED.value, VisitStatus.CLOSED.value):
        raise ProcedureError(f"The visit is {visit.status.lower()}")
    service = await session.get(Service, service_id)
    if service is None or not service.is_active or service.category != "procedure":
        raise ProcedureInvalid("Pick an active procedure from the tariff")
    qty = Decimal(str(qty))
    if qty <= 0:
        raise ProcedureInvalid("Quantity must be greater than zero")
    quote = await resolve_price(session, service.id, rate_plan_id=visit.rate_plan_id, facility_id=visit.facility_id,
                                on=await tenant_today(session))
    if quote is None:
        raise ProcedureInvalid(f"{service.name} has no price in the tariff")
    order = ProcedureOrder(id=uuid.uuid4(), visit_id=visit.id, patient_id=visit.patient_id, service_id=service.id,
                           service_name=service.name, qty=qty, unit_price=quote.amount,
                           rate_plan_id=quote.rate_plan_id, status="ORDERED", notes=(notes or "").strip() or None,
                           ordered_by=ordered_by, ordered_at=datetime.now(timezone.utc))
    session.add(order)
    await session.flush()
    return order


async def locked_order(session: AsyncSession, order_id: uuid.UUID) -> ProcedureOrder:
    order = await session.scalar(select(ProcedureOrder).where(ProcedureOrder.id == order_id).with_for_update())
    if order is None:
        raise ProcedureError("Procedure order not found")
    return order


async def bill(session: AsyncSession, order: ProcedureOrder, *, billed_by: uuid.UUID):
    """Bill the (locked) order on the visit bill. Returns ``(bill, line)``."""
    if order.billing_status != "UNBILLED":
        raise ProcedureError(f"The procedure is already {order.billing_status.lower()}")
    if order.status == "CANCELLED":
        raise ProcedureError("The procedure was cancelled")
    visit = await session.get(Visit, order.visit_id)
    if visit is None or visit.status == VisitStatus.CANCELLED.value:
        raise ProcedureError("The visit is cancelled")
    service = await session.get(Service, order.service_id)
    patient = await session.get(Patient, order.patient_id)
    invoice = await open_visit_bill(session, visit, uhid=patient.uhid if patient else None)  # locks the visit
    if await visit_has_line(session, visit.id, PROCEDURE_SOURCE, str(order.id)):
        raise ProcedureError("This procedure is already on the bill")
    [line] = await add_lines(session, invoice, [LineInput(
        description=f"Procedure: {order.service_name}", qty=d(order.qty), rate=d(order.unit_price),
        gst_rate=d(service.gst_rate) if service else d(0),
        hsn_sac=(service.sac_hsn if service else None) or DEFAULT_SAC, service_id=order.service_id,
        source=PROCEDURE_SOURCE, source_ref=str(order.id), details={"procedure_order_id": str(order.id)},
    )])
    now = datetime.now(timezone.utc)
    order.billing_status, order.billed_by, order.billed_at, order.invoice_line_id = "BILLED", billed_by, now, line.id
    if visit.billing_started_at is None:
        visit.billing_started_at = now
    await session.flush()
    return invoice, line


async def decline(session: AsyncSession, order: ProcedureOrder, *, by: uuid.UUID, reason: str) -> None:
    """The patient does not want the procedure: never billed, and not to be done."""
    if not (reason or "").strip():
        raise ProcedureInvalid("A reason is required")
    if order.billing_status != "UNBILLED":
        raise ProcedureError(f"The procedure is already {order.billing_status.lower()}")
    if order.status == "DONE":
        raise ProcedureError("The procedure was already done; bill it or leave it unbilled")
    now = datetime.now(timezone.utc)
    order.billing_status = "DECLINED"
    if order.status == "ORDERED":
        order.status, order.cancelled_by, order.cancelled_at = "CANCELLED", by, now
        order.cancel_reason = f"Declined by patient: {reason.strip()}"
    await session.flush()


async def is_paid(session: AsyncSession, order: ProcedureOrder) -> bool:
    if order.billing_status != "BILLED" or order.invoice_line_id is None:
        return False
    status = await session.scalar(select(Invoice.status).join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
                                  .where(InvoiceLine.id == order.invoice_line_id))
    return status == "paid"


async def mark_done(session: AsyncSession, order: ProcedureOrder, *, performed_by: uuid.UUID,
                    notes: str | None = None, urgent: bool = False, urgent_reason: str | None = None) -> None:
    """Clinical completion; adds no charge. Needs the bill paid, or ``urgent`` with a reason."""
    if order.status != "ORDERED":
        raise ProcedureError(f"The procedure is already {order.status.lower()}")
    if urgent:
        if not (urgent_reason or "").strip():
            raise ProcedureInvalid("Say why it is urgent")
        order.urgent, order.urgent_reason = True, urgent_reason.strip()
    elif not await is_paid(session, order):
        raise ProcedureError("Not paid yet: send the patient to reception, or mark it urgent")
    order.status, order.performed_by, order.performed_at = "DONE", performed_by, datetime.now(timezone.utc)
    order.performed_notes = (notes or "").strip() or None
    await session.flush()


async def cancel(session: AsyncSession, order: ProcedureOrder, *, cancelled_by: uuid.UUID, reason: str) -> None:
    if not (reason or "").strip():
        raise ProcedureInvalid("A reason is required")
    if order.status != "ORDERED":
        raise ProcedureError(f"The procedure is already {order.status.lower()}")
    if order.billing_status == "BILLED":
        raise ProcedureError("The procedure is on the bill: refund it with a credit note first")
    order.status, order.cancelled_by = "CANCELLED", cancelled_by
    order.cancelled_at, order.cancel_reason = datetime.now(timezone.utc), reason.strip()
    await session.flush()


__all__ = ["PROCEDURE_SOURCE", "ProcedureError", "ProcedureInvalid", "bill", "cancel", "decline", "is_paid",
           "locked_order", "mark_done", "order_procedure"]
