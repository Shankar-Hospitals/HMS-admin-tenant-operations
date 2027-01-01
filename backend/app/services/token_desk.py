"""HMS-R011: a token is the desk's handle on a visit, so cancelling or moving it carries the visit, its appointment and
its bill along, in one transaction.

Cancel
    Possible until the doctor calls the patient. The visit and the appointment are cancelled, and so is a bill on which
    nothing was collected. Money already collected stays on the bill as paid and is reported as ``refund_due``:
    returning it is a billing decision (credit note), never a side effect of the desk (BD-07 default).

Another doctor or department
    Possible until the pre-vitals are complete. From then on the patient is in the doctor's queue, and only a recorded
    hand-over changes the doctor (BD-01, ``visit_handover``). The old appointment is cancelled, which frees its place,
    and the patient takes a place with the new doctor under the walk-in rules. The consultation line becomes the new
    doctor's fee, with the free follow-up rule applied again. A higher fee leaves a balance to collect; a lower one
    leaves the bill at what was collected and reports the difference as ``refund_due``.

The visit row is locked first, then the appointment, then the bills, so the doctor's or nurse's call and the desk's
change cannot both win. The caller commits.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.appointment import Appointment
from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import CLOSED_INVOICE_STATUSES, Invoice
from app.models.tenant.patient import Patient
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.services import billing_controls, covers, follow_up, tariff
from app.services.appointment_status import actor_id, can_transition, set_status
from app.services.audit_service import record_audit
from app.services.invoice_lines import (
    VISIT_BILL_SOURCE, ZERO, LineInput, compute_line, consultation_line, d, invoice_lines, registration_bill,
    replace_line,
)
from app.services.outbox import EventType, appointment_payload, emit_event
from app.services.patient_routing import follow_bill
from app.services.token_allocation import move_token_to_scope
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService
from app.services.walkin_booking import book_walkin

BEFORE_DOCTOR_QUEUE = (VisitStatus.REGISTERED.value, VisitStatus.WAITING_FOR_NURSE.value, VisitStatus.IN_PRE_VITAL.value)
CANCELLABLE = (*BEFORE_DOCTOR_QUEUE, VisitStatus.WAITING_FOR_DOCTOR.value)


@dataclass
class DeskResult:
    refund_due: Decimal = ZERO      # collected, and to be given back by billing
    open_charges: Decimal = ZERO    # left to collect on a bill the desk did not touch


async def _visit(session: AsyncSession, token: QueueToken) -> Visit | None:
    """The token's visit, locked and as it is now."""
    lock = select(Visit).with_for_update().execution_options(populate_existing=True)
    if token.visit_id:
        return await session.scalar(lock.where(Visit.id == token.visit_id))
    # Tokens issued before visit_id existed.
    stmt = lock.where(Visit.patient_id == token.patient_id, Visit.status.in_(CANCELLABLE))
    if token.appointment_id:
        stmt = stmt.where(Visit.appointment_id == token.appointment_id)
    elif token.department_id:
        stmt = stmt.where(Visit.department_id == token.department_id)
    return (await session.scalars(stmt)).first()


async def locked_token(session: AsyncSession, token_id: uuid.UUID, *, verb: str) -> tuple[QueueToken, Visit | None]:
    token = await session.get(QueueToken, token_id)
    if token is None:
        raise HTTPException(status_code=404, detail="Token not found")
    visit = await _visit(session, token)
    token = await session.scalar(select(QueueToken).where(QueueToken.id == token_id).with_for_update()
                                 .execution_options(populate_existing=True))
    if token.status != "checked_in":
        raise HTTPException(status_code=400, detail=f"Only checked_in tokens can be {verb}")
    return token, visit


async def _live_bills(session: AsyncSession, visit: Visit) -> list[Invoice]:
    return list((await session.scalars(select(Invoice).where(
        Invoice.visit_id == visit.id, Invoice.status.not_in(CLOSED_INVOICE_STATUSES)
    ).order_by(Invoice.created_at).with_for_update().execution_options(populate_existing=True))).all())


def _refundable(bill: Invoice) -> Decimal:
    return d(bill.paid_amount) - d(bill.refunded_amount)


async def _cancel_appointment(session: AsyncSession, appointment_id: uuid.UUID | None, current_user: dict, reason: str) -> None:
    if appointment_id is None:
        return
    appt = await session.scalar(select(Appointment).where(Appointment.id == appointment_id).with_for_update())
    if appt is None or not can_transition(appt.status, "cancelled"):
        return
    previous = appt.status
    set_status(session, appt, "cancelled", actor_id(current_user), reason)
    emit_event(session, EventType.APPOINTMENT_CANCELLED, ("appointment", appt.id),
               {**appointment_payload(appt), "previous_status": previous})


# ── cancel ────────────────────────────────────────────────────────────────────

async def _settle_cancelled_bill(session: AsyncSession, bill: Invoice, current_user: dict, reason: str,
                                 result: DeskResult) -> None:
    lines = await invoice_lines(session, bill.id)
    only_consultation = bill.source == VISIT_BILL_SOURCE and all(li.source == "consultation" for li in lines)
    before = {"status": bill.status, "total": str(bill.total)}
    if d(bill.paid_amount) > 0:
        result.refund_due += _refundable(bill)
        if bill.status == "paid":
            return
        if only_consultation and len(lines) == 1 and d(lines[0].gst_rate) == 0:
            # Part-paid: nothing more is owed, and only a settled bill can be refunded with a credit note.
            line = lines[0]
            await replace_line(session, bill, line, LineInput(
                description=line.description, rate=d(bill.paid_amount), hsn_sac=line.hsn_sac, service_id=line.service_id,
                source=line.source, source_ref=line.source_ref))
            bill.paid_at = bill.paid_at or datetime.now(timezone.utc)
        else:
            result.open_charges += d(bill.total) - d(bill.paid_amount)
            return
    elif bill.status == "paid":         # a free follow-up: nothing collected, nothing owed
        return
    elif only_consultation:
        by = uuid.UUID(str(current_user["sub"]))
        billing_controls.mark_cancelled(bill, cancelled_by=by, approved_by=by, reason=reason)
        await follow_bill(session, bill, current_user)
    else:                               # something else was charged: billing decides
        result.open_charges += d(bill.total)
        return
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="invoice", resource_id=bill.id,
                 visit_id=bill.visit_id, old_value=before, new_value={"status": bill.status, "total": str(bill.total)},
                 reason=f"Visit cancelled at the desk: {reason}")


async def cancel(session: AsyncSession, token_id: uuid.UUID, reason: str, current_user: dict) -> tuple[QueueToken, DeskResult]:
    token, visit = await locked_token(session, token_id, verb="cancelled")
    result = DeskResult()
    if visit is not None and visit.status != VisitStatus.CANCELLED.value:
        if visit.status == VisitStatus.IN_CONSULTATION.value:
            raise HTTPException(status_code=409, detail="The doctor has already called this patient in. The doctor "
                                                        "completes the consultation instead.")
        if visit.status not in CANCELLABLE:
            raise HTTPException(status_code=409, detail="The consultation has already taken place, so the visit cannot be cancelled.")
        await VisitWorkflowService.transition(session, visit, VisitStatus.CANCELLED, current_user.get("sub"),
                                              VisitTransitionSource.CANCELLED)
        await _cancel_appointment(session, visit.appointment_id or token.appointment_id, current_user, reason)
        for bill in await _live_bills(session, visit):
            await _settle_cancelled_bill(session, bill, current_user, reason, result)
    token.status = "cancelled"
    token.notes = reason
    token.cancelled_at = datetime.now(timezone.utc)
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="queue_token", resource_id=token.id,
                 patient_id=token.patient_id, visit_id=visit.id if visit else None, reason=reason,
                 new_value={"refund_due": str(result.refund_due), "open_charges": str(result.open_charges)})
    await session.flush()
    return token, result


# ── another doctor or department ──────────────────────────────────────────────

async def _reprice(session: AsyncSession, visit: Visit, doctor: Doctor, patient: Patient, now: datetime) -> Decimal:
    """Make the consultation charge the new doctor's; returns what has to be given back."""
    fee = await tariff.consultation_fee(session, doctor, rate_plan_id=visit.rate_plan_id, facility_id=visit.facility_id,
                                        on=await tariff.tenant_today(session))
    follow = await follow_up.apply_at_check_in(session, visit.patient_id, doctor, requested=False, now=now)
    waived = follow.eligible and fee > 0
    visit.follow_up_of_visit_id = follow.index_visit_id if waived else None
    await covers.release(session, visit)

    bills = [b for b in await _live_bills(session, visit) if b.source == VISIT_BILL_SOURCE]
    for bill in bills:
        lines = await invoice_lines(session, bill.id)
        line = next((li for li in lines if li.source == "consultation"), None)
        if line is None:
            continue
        if d(bill.refunded_amount) > 0:
            raise HTTPException(status_code=409, detail="Part of this bill was already refunded. Cancel the token and "
                                                        "issue a new one with the other doctor.")
        # The old order would still collect the old fee; the payment screen or "resend" makes a new one.
        bill.razorpay_order_id = None
        settled_free = bill.status == "paid" and d(bill.paid_amount) == 0
        paid, others = d(bill.paid_amount), sum((d(li.total) for li in lines if li is not line), ZERO)
        cover = None if waived or fee <= 0 else await covers.use(session, visit, doctor, fee)
        free = waived or (cover is not None and cover.discount >= fee)
        new = await consultation_line(session, doctor, fee, waived=waived and paid == 0, cover=None if free and paid > 0 else cover)
        if not waived and cover is None and not settled_free and not (line.details or {}).get("cover"):       # an approved discount stays with the patient
            new.discount = min(d(line.discount), d(new.rate))
        charge = ZERO if free else compute_line(new).total
        refund = max(paid - others - charge, ZERO)
        if refund > 0:      # keep the bill at what was collected, so that a credit note can return the difference
            keep = paid - others if d(new.gst_rate) == 0 else d(line.rate)
            new.rate, new.discount = keep, ZERO
        await replace_line(session, bill, line, new)
        if paid == 0 and d(bill.total) == 0:
            bill.status, bill.payment_method, bill.paid_at = "paid", "follow_up" if waived else cover.method if cover else None, now
            visit.billing_completed_at = now
        elif settled_free or d(bill.total) > paid:
            bill.paid_at = visit.billing_completed_at = None
            if settled_free:
                bill.payment_method = None
        elif bill.status == "paid":
            bill.paid_at = bill.paid_at or now
        bill.refund_due = refund
        return refund
    await registration_bill(session, visit, doctor, fee, waive_fee=waived, uhid=patient.uhid, now=now)
    return ZERO


async def move(session: AsyncSession, token: QueueToken, visit: Visit | None, *, doctor_id: uuid.UUID | None,
               department_id: uuid.UUID | None, override_reason: str | None, current_user: dict) -> DeskResult:
    """Give the token's visit another doctor and/or department. Raises ``WalkInRefused`` when the doctor is full."""
    if visit is None or visit.status not in BEFORE_DOCTOR_QUEUE:
        raise HTTPException(status_code=409, detail=(
            "The patient is already in the doctor's queue. Another doctor of the department can take the patient over, "
            "or a hospital admin can assign one." if visit is not None and visit.status == VisitStatus.WAITING_FOR_DOCTOR.value
            else "The doctor can no longer be changed on this token."))
    doctor = await session.get(Doctor, doctor_id) if doctor_id else None
    if doctor_id and (doctor is None or not doctor.is_active):
        raise HTTPException(status_code=422, detail="Choose an active doctor")
    if doctor is None and token.doctor_id is not None:
        raise HTTPException(status_code=422, detail="Choose a doctor of the new department")
    department_id = department_id or (doctor.department_id if doctor else None) or token.department_id
    if doctor is not None and doctor.department_id and doctor.department_id != department_id:
        raise HTTPException(status_code=422, detail="The doctor does not belong to the chosen department")

    now = datetime.now(timezone.utc)
    before = {"doctor_id": str(visit.doctor_id) if visit.doctor_id else None,
              "department_id": str(visit.department_id) if visit.department_id else None, "token_no": token.token_no}
    result = DeskResult()
    if doctor is not None and doctor.id != visit.doctor_id:
        patient = await session.get(Patient, visit.patient_id)
        await _cancel_appointment(session, visit.appointment_id, current_user, f"moved to {doctor.full_name} at the desk")
        await session.flush()
        booking = await book_walkin(session, patient=patient, doctor_id=doctor.id, department_id=department_id,
                                    current_user=current_user, override_reason=override_reason)
        await session.flush()
        visit.appointment_id = token.appointment_id = booking.appointment.id
        visit.facility_id = booking.appointment.facility_id
        result.refund_due = await _reprice(session, visit, doctor, patient, now)
        visit.doctor_id = token.doctor_id = doctor.id
    if department_id != token.department_id:
        # Numbers run per department; keeping the old one could put two patients with one number in the same queue.
        token.department_id = department_id
        await move_token_to_scope(session, token, current_user.get("timezone"))
    visit.department_id = department_id
    if doctor is not None and visit.appointment_id is not None and before["doctor_id"] != str(doctor.id):
        appt = await session.get(Appointment, visit.appointment_id)
        emit_event(session, EventType.APPOINTMENT_CHECKED_IN, ("appointment", appt.id), {
            **appointment_payload(appt), "visit_id": visit.id, "token_id": token.id, "token_no": token.token_no,
            "queue_type": token.queue_type})
    record_audit(session, current_user=current_user, action="MOVE", resource_type="queue_token", resource_id=token.id,
                 patient_id=token.patient_id, visit_id=visit.id, old_value=before,
                 new_value={"doctor_id": str(visit.doctor_id) if visit.doctor_id else None,
                            "department_id": str(department_id) if department_id else None, "token_no": token.token_no,
                            "refund_due": str(result.refund_due)})
    await session.flush()
    return result
