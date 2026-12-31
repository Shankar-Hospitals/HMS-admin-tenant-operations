"""HMS-R009: the billing home. Bills to collect and paid today, and a search over every bill of the facility."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import BillingApprovalRequest, Invoice, Refund
from app.models.tenant.patient import Patient
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.invoice import ApprovalRequestItem, ApprovalRequestRead, BillingWorkItem
from app.services import patient_labels, patient_search, tariff, worklist

STATES = {"unpaid": ("draft", "pending"), "part_paid": ("partially_paid",), "paid": ("paid",)}
DUE = STATES["unpaid"] + STATES["part_paid"]
MAX_WITHOUT_BILL = 20


def _due(facility_id: uuid.UUID | None) -> tuple:
    """What counts as money to collect, here and in the day-end report."""
    return (Invoice.status.in_(DUE), Invoice.total > Invoice.paid_amount,
            *(() if facility_id is None else (Visit.facility_id == facility_id,)))


def _refund_failed():
    """HMS-R044: Razorpay refused, so the patient still waits for the money."""
    return select(Refund.id).where(Refund.invoice_id == Invoice.id, Refund.status == "failed").exists()


async def dues(session: AsyncSession, facility_id: uuid.UUID | None, *, start: datetime | None = None,
               end: datetime | None = None) -> tuple[Decimal, int]:
    """(amount, number of bills) still to collect on bills made from ``start`` up to ``end``."""
    stmt = select(func.coalesce(func.sum(Invoice.total - Invoice.paid_amount), 0), func.count()).select_from(Invoice).join(
        Visit, Visit.id == Invoice.visit_id).where(*_due(facility_id))
    if start is not None:
        stmt = stmt.where(Invoice.created_at >= start)
    if end is not None:
        stmt = stmt.where(Invoice.created_at < end)
    amount, count = (await session.execute(stmt)).one()
    return Decimal(str(amount)).quantize(Decimal("0.01")), count


async def bills(session: AsyncSession, facility_id: uuid.UUID, *, state: str, older: bool, q: str, page: int,
                page_size: int, response: Response | None) -> list[BillingWorkItem]:
    start = await worklist.today_start(session)
    stmt = select(Invoice).join(Visit, Visit.id == Invoice.visit_id).where(Visit.facility_id == facility_id)
    if q:       # every bill, whatever its date or state
        stmt = stmt.join(Patient, Patient.id == Visit.patient_id).where(patient_search.matches(
            q, Invoice.visit_id, today_start=start, also=(Invoice.receipt_number.icontains(q, autoescape=True),)))
    elif state == "to_refund":      # HMS-R042: whatever their date
        stmt = stmt.where(or_(
            and_(Invoice.status != "cancelled", Invoice.paid_amount > Invoice.refunded_amount,
                 (Visit.status == VisitStatus.CANCELLED.value) | (Invoice.refund_due > 0)),
            _refund_failed()))
    else:
        stmt = stmt.where(Invoice.status.in_(STATES[state]))
        if state != "paid":
            stmt = stmt.where(*_due(None))
        if state == "paid":
            stmt = stmt.where(Invoice.paid_at >= start)
        else:
            stmt = stmt.where(Invoice.created_at < start if older else Invoice.created_at >= start)
    rows = await worklist.fetch(session, stmt, order_by=(Invoice.created_at.desc(),), key=Invoice.id, page=page,
                                page_size=page_size, response=response)
    without_bill: list[Visit] = []
    if q and page == 1:     # today's patients nobody has billed yet
        without_bill = list((await session.scalars(
            select(Visit).join(Patient, Patient.id == Visit.patient_id).where(
                Visit.facility_id == facility_id, Visit.created_at >= start, Visit.status != "CANCELLED",
                ~select(Invoice.id).where(Invoice.visit_id == Visit.id, Invoice.status != "cancelled").exists(),
                patient_search.matches(q, Visit.id, today_start=start),
            ).order_by(Visit.created_at.desc()).limit(MAX_WITHOUT_BILL))).all())
    return await _present(session, rows, without_bill)


def _refund_due(bill: Invoice, visit: Visit) -> Decimal:
    if bill.status == "cancelled":
        return Decimal("0")
    kept = Decimal(str(bill.paid_amount or 0)) - Decimal(str(bill.refunded_amount or 0))
    return kept if visit.status == VisitStatus.CANCELLED.value else min(kept, Decimal(str(bill.refund_due or 0)))


async def _present(session: AsyncSession, invoices: list[Invoice], without_bill: list[Visit]) -> list[BillingWorkItem]:
    visits = await worklist.load(session, Visit, (i.visit_id for i in invoices)) | {v.id: v for v in without_bill}
    patients = await worklist.load(session, Patient, (v.patient_id for v in visits.values()))
    doctors = await worklist.load(session, Doctor, (v.doctor_id for v in visits.values()))
    tokens = dict((await session.execute(select(QueueToken.visit_id, QueueToken.token_no).where(
        QueueToken.visit_id.in_(visits)).order_by(QueueToken.issued_at))).all()) if visits else {}

    failed = set(await session.scalars(select(Refund.invoice_id).where(
        Refund.invoice_id.in_([i.id for i in invoices]), Refund.status == "failed"))) if invoices else set()
    today = await tariff.tenant_today(session)

    def item(visit: Visit, **bill) -> BillingWorkItem:
        patient, doctor = patients[visit.patient_id], doctors.get(visit.doctor_id)
        return BillingWorkItem(visit_id=visit.id, patient_name=f"{patient.first_name} {patient.last_name}".strip(), **patient_labels.identity(patient, today),
                               token_no=tokens.get(visit.id), doctor_name=doctor.full_name if doctor else None, **bill)

    return [item(visits[i.visit_id], id=i.id, status=i.status, source=i.source, total=i.total, paid_amount=i.paid_amount,
                 balance=i.balance, refund_due=_refund_due(i, visits[i.visit_id]), refund_failed=i.id in failed,
                 visit_cancelled=visits[i.visit_id].status == VisitStatus.CANCELLED.value, receipt_number=i.receipt_number, created_at=i.created_at) for i in invoices] + [
        item(v, id=v.id, status="no_bill", created_at=v.created_at) for v in without_bill]


async def with_bills(session: AsyncSession, requests: list[BillingApprovalRequest]) -> list[ApprovalRequestItem]:
    """HMS-R042: approval requests with the patient and total of their bill, so that the approver knows what is asked."""
    bills_ = await worklist.load(session, Invoice, (r.invoice_id for r in requests))
    visits = await worklist.load(session, Visit, (b.visit_id for b in bills_.values()))
    patients = await worklist.load(session, Patient, (v.patient_id for v in visits.values()))
    today = await tariff.tenant_today(session) if requests else None
    items = []
    for request in requests:
        bill = bills_[request.invoice_id]
        patient = patients[visits[bill.visit_id].patient_id]
        items.append(ApprovalRequestItem(
            **ApprovalRequestRead.model_validate(request).model_dump(), **patient_labels.identity(patient, today),
            visit_id=bill.visit_id, bill_total=bill.total, patient_name=f"{patient.first_name} {patient.last_name}".strip()))
    return items
