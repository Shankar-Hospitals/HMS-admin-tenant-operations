"""HMS-R070 (decision 1 Jan 2027): OPD lab tests are billed and paid at the billing desk before the lab starts.

Ordering adds no charge. The desk puts the order on the visit's lab bill (``bill``), or records that the patient does not
want the tests (``decline``). The lab can take the first sample once the order is paid (``require_paid``). Never held
back: an emergency token, an order the lab has started (a rejected sample is taken again), and a hospital that chose to
let the lab start first or has no billing. What is still unbilled then is billed when the results are verified, as before.

Lock order: the visit, then the order, as the doctor does when saving the prescription.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import ensure_feature_enabled
from app.models.tenant.invoice import CLOSED_INVOICE_STATUSES, Invoice, InvoiceLine
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.lab_sample import LabSample
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.services import hospital_settings
from app.services.audit_service import record_audit
from app.services.invoice_lines import d
from app.services.lab_billing_service import LabPricingError, create_lab_invoice_if_needed

NOT_STARTED = ("ordered", "sample_pending")
DONE = ("verified", "completed")
UNPAID = "These tests are not paid yet. Send the patient to the billing desk. If care cannot wait, ask the desk to mark the " \
         "token as an emergency."


async def payments(session: AsyncSession, orders: Iterable[LabOrder]) -> dict[uuid.UUID, bool]:
    """For each order that is on a live bill: whether its tests are paid. An order that is missing is not billed.

    Payments count from the top of the bill, so tests added later do not hold back the ones already paid.
    """
    orders = list(orders)
    if not orders:
        return {}
    found: dict[uuid.UUID, bool] = {}
    of_package = {o.id: o.patient_package_id for o in orders if o.patient_package_id}
    if of_package:      # A-31: paid with the package; once that has ended they are ordinary tests again
        from app.services.packages import standing
        states_ = await standing(session, set(of_package.values()))
        found = {order_id: states_[p] == "paid" for order_id, p in of_package.items() if states_[p] != "ended"}
    for order_id, total, paid in (await session.execute(select(
            Invoice.lab_order_id, Invoice.total, Invoice.paid_amount).where(
            Invoice.lab_order_id.in_([o.id for o in orders]), Invoice.status.not_in(CLOSED_INVOICE_STATUSES)))).all():
        found[order_id] = d(paid) >= d(total)       # bills of one order, from before A-14
    rows = (await session.execute(select(InvoiceLine, Invoice).join(Invoice, Invoice.id == InvoiceLine.invoice_id).where(
        Invoice.visit_id.in_({o.visit_id for o in orders}), Invoice.status.not_in(CLOSED_INVOICE_STATUSES))
        .order_by(InvoiceLine.invoice_id, InvoiceLine.line_no))).all()
    bills: dict[uuid.UUID, tuple[Invoice, list[InvoiceLine]]] = {}
    for line, invoice in rows:
        bills.setdefault(invoice.id, (invoice, []))[1].append(line)
    wanted = {str(o.id): o.id for o in orders}
    for invoice, lines in bills.values():
        still_to_come = sum((d(line.total) for line in lines), d(0))
        for line in lines:
            still_to_come -= d(line.total)
            order_id = wanted.get((line.source_ref or "").split(":")[0]) if line.source == "lab" else None
            if order_id is not None:        # the last line of the order decides
                found[order_id] = d(invoice.paid_amount) >= d(invoice.total) - still_to_come
    return found


async def _pays_first(session: AsyncSession, current_user: dict) -> bool:
    if await hospital_settings.get_setting(session, hospital_settings.LAB_PAYMENT) != "first":
        return False
    try:
        await ensure_feature_enabled("billing", current_user, session)
    except HTTPException:
        return False        # without billing there is no desk to pay at
    return True


async def states(session: AsyncSession, orders: Iterable[LabOrder], current_user: dict) -> dict[uuid.UUID, str | None]:
    """``waiting`` (the lab may not start), ``paid``, ``billed`` (started or an emergency, not paid) or None, not billed."""
    orders = list(orders)
    paid = await payments(session, orders)
    result = {o.id: {True: "paid", False: "billed"}.get(paid.get(o.id)) for o in orders}
    held = [o for o in orders if o.status in NOT_STARTED and result[o.id] != "paid"]
    if not held or not await _pays_first(session, current_user):
        return result
    started = set(await session.scalars(select(LabSample.lab_order_id).where(LabSample.lab_order_id.in_([o.id for o in held]))))
    emergencies = set(await session.scalars(select(QueueToken.visit_id).where(
        QueueToken.visit_id.in_({o.visit_id for o in held}), QueueToken.priority == "emergency", QueueToken.status != "cancelled")))
    for order in held:
        if order.id not in started and order.visit_id not in emergencies:
            result[order.id] = "waiting"
    return result


async def require_paid(session: AsyncSession, order: LabOrder, current_user: dict) -> None:
    """Call before the lab takes on an order (402 until it is paid)."""
    if (await states(session, [order], current_user))[order.id] == "waiting":
        raise HTTPException(status_code=402, detail=UNPAID)


async def _locked(session: AsyncSession, order_id: uuid.UUID, facility_id: uuid.UUID) -> tuple[LabOrder, Visit]:
    visit_id = await session.scalar(select(LabOrder.visit_id).where(LabOrder.id == order_id, LabOrder.facility_id == facility_id))
    visit = await session.scalar(select(Visit).where(Visit.id == visit_id).with_for_update()) if visit_id else None
    order = await session.scalar(select(LabOrder).where(LabOrder.id == order_id).with_for_update()) if visit else None
    if order is None:
        raise HTTPException(status_code=404, detail="Lab order not found")
    return order, visit


async def bill(session: AsyncSession, order_id: uuid.UUID, facility_id: uuid.UUID, current_user: dict) -> tuple[LabOrder, Invoice]:
    """Put the order on the visit's lab bill, once. A declined order that the patient wants after all is taken up again."""
    order, visit = await _locked(session, order_id, facility_id)
    if visit.status == VisitStatus.CANCELLED.value:
        raise HTTPException(status_code=409, detail="The visit is cancelled.")
    if not order.tests:
        raise HTTPException(status_code=409, detail="There are no tests on this order.")
    try:
        invoice = await create_lab_invoice_if_needed(session, lab_order_id=order.id, visit_id=visit.id, tests=order.tests,
                                                     patient_id=visit.patient_id, current_user=current_user)
    except LabPricingError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if order.status == "cancelled":
        order.status = "ordered"
        order.cancelled_at = order.cancelled_by = order.cancel_reason = None
        record_audit(session, current_user=current_user, action="UPDATE", resource_type="lab_order", resource_id=order.id,
                     patient_id=visit.patient_id, visit_id=visit.id, old_value={"status": "cancelled"}, new_value={"status": "ordered"})
    if visit.billing_started_at is None:
        visit.billing_started_at = datetime.now(timezone.utc)
    await session.flush()
    return order, invoice


async def decline(session: AsyncSession, order_id: uuid.UUID, facility_id: uuid.UUID, reason: str, current_user: dict) -> LabOrder:
    """The patient does not want the tests: nothing is billed and the lab does not do them."""
    order, visit = await _locked(session, order_id, facility_id)
    if order.status not in NOT_STARTED:
        raise HTTPException(status_code=409, detail="The lab has already started on these tests." if order.status != "cancelled"
                            else "These tests are already marked as declined.")
    if order.id in await payments(session, [order]):
        raise HTTPException(status_code=409, detail="These tests are on a bill. Cancel or refund the bill first.")
    previous, order.status = order.status, "cancelled"
    order.cancelled_at, order.cancelled_by, order.cancel_reason = datetime.now(timezone.utc), uuid.UUID(str(current_user["sub"])), reason
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="lab_order", resource_id=order.id,
                 patient_id=visit.patient_id, visit_id=visit.id, old_value={"status": previous}, new_value={"status": "cancelled"},
                 reason=reason)
    await session.flush()
    return order


async def ordered_test(session: AsyncSession, visit_id: uuid.UUID, lab_test_id: uuid.UUID) -> bool:
    """Whether this test waits on an order of the visit that is not billed yet, so that it is not charged twice."""
    orders = [o for o in (await session.scalars(select(LabOrder).where(
        LabOrder.visit_id == visit_id, LabOrder.status != "cancelled"))).all()
        if any(str(t.get("test_id")) == str(lab_test_id) for t in o.tests or [])]
    billed = await payments(session, orders)
    return any(o.id not in billed for o in orders)
