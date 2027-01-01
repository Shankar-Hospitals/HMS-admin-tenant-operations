"""A-20: MIS reports — OPD census, revenue, collections and appointment no-shows.

All four take a UTC window ``[start, end)`` built from tenant-local dates (``day_window``) and an optional
facility. Every figure is a plain SUM/COUNT over the underlying rows, so a report's totals always equal the
sum of its groups and of the records behind them.

Bases (also in docs/API.md):
- Census: visits by registration time (``registered_at``, else ``created_at``), cancelled visits left out.
  A visit is *new* when the patient has no earlier non-cancelled visit, otherwise *repeat*. Channel is the
  linked appointment's channel; a visit with no appointment counts as ``desk``.
- Revenue: invoice lines by bill date (``invoices.created_at``), cancelled bills left out, less credit-note
  lines by credit-note date. Lab and pharmacy lines are their own departments (``Laboratory``, ``Pharmacy``);
  every visit line counts towards the visit's doctor. Retail counter sales are a ``Pharmacy counter``
  department with no doctor, less retail returns by return date.
- Collections: captured hospital payments and retail pharmacy payments by ``paid_at``, by payment mode;
  refunds (hospital refunds and retail returns) by their date.
- No-shows: appointments by slot time, held and cancelled left out. Rate = no-shows / (attended + no-shows),
  where attended is checked_in or completed; appointments still scheduled/confirmed are reported as pending.
- Vitals skipped (HMS-R045): the visits of the census that went to the doctor without pre-vitals, and how many of them
  had their vitals taken afterwards.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, case, cast, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.public.user import User
from app.models.tenant.appointment import Appointment
from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import CreditNote, CreditNoteLine, Invoice, InvoiceLine, Payment, Refund
from app.models.tenant.pharmacy_retail_sale import PharmacyRetailInvoice, PharmacyRetailPayment, PharmacyRetailReturn
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit, VisitStatus
from app.models.tenant.vitals import Vitals
from app.services import prepayments
from app.services.vitals_skip import REASONS

ZERO = Decimal("0.00")
MAX_RANGE_DAYS = 366
ATTENDED = ("checked_in", "completed")
PENDING = ("scheduled", "confirmed")


def day_window(zone: ZoneInfo, start_date: date, end_date: date) -> tuple[datetime, datetime]:
    """UTC bounds of the tenant-local days ``start_date`` .. ``end_date`` inclusive."""
    start = datetime.combine(start_date, time.min, tzinfo=zone).astimezone(timezone.utc)
    end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=zone).astimezone(timezone.utc)
    return start, end


def _money(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(Decimal("0.01"))


# ── OPD census ──────────────────────────────────────────────────────────────

async def opd_census(session: AsyncSession, *, start: datetime, end: datetime,
                     facility_id: uuid.UUID | None = None) -> dict[str, Any]:
    earlier = aliased(Visit)
    seen_at = func.coalesce(Visit.registered_at, Visit.created_at)
    earlier_at = func.coalesce(earlier.registered_at, earlier.created_at)
    has_earlier = select(earlier.id).where(
        earlier.patient_id == Visit.patient_id,
        earlier.status != VisitStatus.CANCELLED.value,
        (earlier_at < seen_at) | and_(earlier_at == seen_at, earlier.id < Visit.id),
    ).exists()
    conditions = [seen_at >= start, seen_at < end, Visit.status != VisitStatus.CANCELLED.value]
    if facility_id:
        conditions.append(Visit.facility_id == facility_id)
    base = (
        select(
            cast(Visit.department_id, String).label("dept_key"),
            func.coalesce(Department.name, "Unassigned").label("dept_name"),
            cast(Visit.doctor_id, String).label("doctor_key"),
            func.coalesce(Doctor.full_name, "Unassigned").label("doctor_name"),
            func.coalesce(Appointment.channel, "desk").label("channel"),
            case((has_earlier, 0), else_=1).label("is_new"),
        )
        .select_from(Visit)
        .outerjoin(Department, Department.id == Visit.department_id)
        .outerjoin(Doctor, Doctor.id == Visit.doctor_id)
        .outerjoin(Appointment, Appointment.id == Visit.appointment_id)
        .where(*conditions)
    ).subquery()

    async def grouped(key, name):
        rows = (await session.execute(
            select(key, name, func.count(), func.sum(base.c.is_new)).group_by(key, name).order_by(func.count().desc(), name)
        )).all()
        return [{"key": k, "name": n, "total": t, "new": int(nw or 0), "repeat": t - int(nw or 0)} for k, n, t, nw in rows]

    total, new = (await session.execute(select(func.count(), func.sum(base.c.is_new)))).one()
    return {
        "total": total, "new": int(new or 0), "repeat": total - int(new or 0),
        "by_department": await grouped(base.c.dept_key, base.c.dept_name),
        "by_doctor": await grouped(base.c.doctor_key, base.c.doctor_name),
        "by_channel": await grouped(base.c.channel, base.c.channel),
    }


# ── Revenue ─────────────────────────────────────────────────────────────────

def _line_dimensions():
    """Department / doctor / service labels for an invoice line (joined to its visit)."""
    dept_key = case((InvoiceLine.source == "pharmacy", literal("pharmacy")),
                    (InvoiceLine.source == "lab", literal("lab")),
                    else_=func.coalesce(cast(Visit.department_id, String), literal("unassigned")))
    dept_name = case((InvoiceLine.source == "pharmacy", literal("Pharmacy")),
                     (InvoiceLine.source == "lab", literal("Laboratory")),
                     else_=func.coalesce(Department.name, literal("Unassigned")))
    doctor_key = func.coalesce(cast(Visit.doctor_id, String), literal("unassigned"))
    doctor_name = func.coalesce(Doctor.full_name, literal("Unassigned"))
    service_key = func.coalesce(cast(InvoiceLine.service_id, String), literal("source:") + InvoiceLine.source)
    service_name = func.coalesce(Service.name, func.initcap(InvoiceLine.source))
    return dept_key, dept_name, doctor_key, doctor_name, service_key, service_name


def _with_line_joins(stmt):
    return (stmt.join(Visit, Visit.id == Invoice.visit_id)
            .outerjoin(Department, Department.id == Visit.department_id)
            .outerjoin(Doctor, Doctor.id == Visit.doctor_id)
            .outerjoin(Service, Service.id == InvoiceLine.service_id))


async def revenue(session: AsyncSession, *, start: datetime, end: datetime,
                  facility_id: uuid.UUID | None = None) -> dict[str, Any]:
    dims = _line_dimensions()
    labels = ("dept_key", "dept_name", "doctor_key", "doctor_name", "service_key", "service_name")
    tax = InvoiceLine.cgst + InvoiceLine.sgst + InvoiceLine.igst

    billed = _with_line_joins(
        select(*(d.label(n) for d, n in zip(dims, labels)),
               InvoiceLine.discount.label("discount"), tax.label("tax"), InvoiceLine.total.label("billed"),
               literal(ZERO).label("credited"))
        .select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
    ).where(Invoice.status != "cancelled", Invoice.created_at >= start, Invoice.created_at < end)

    credited = _with_line_joins(
        select(*(d.label(n) for d, n in zip(dims, labels)),
               literal(ZERO).label("discount"), literal(ZERO).label("tax"), literal(ZERO).label("billed"),
               CreditNoteLine.total.label("credited"))
        .select_from(CreditNoteLine)
        .join(CreditNote, CreditNote.id == CreditNoteLine.credit_note_id)
        .join(InvoiceLine, InvoiceLine.id == CreditNoteLine.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
    ).where(CreditNote.created_at >= start, CreditNote.created_at < end)

    counter = ("pharmacy_counter", "Pharmacy counter", "none", "No doctor (counter sale)",
               "pharmacy_counter", "Pharmacy counter sales")
    counter_cols = [literal(v).label(n) for v, n in zip(counter, labels)]
    retail_billed = select(
        *counter_cols, PharmacyRetailInvoice.discount.label("discount"), PharmacyRetailInvoice.tax.label("tax"),
        PharmacyRetailInvoice.total.label("billed"), literal(ZERO).label("credited"),
    ).where(PharmacyRetailInvoice.created_at >= start, PharmacyRetailInvoice.created_at < end)
    retail_returns = select(
        *counter_cols, literal(ZERO).label("discount"), literal(ZERO).label("tax"), literal(ZERO).label("billed"),
        PharmacyRetailReturn.refund_amount.label("credited"),
    ).where(PharmacyRetailReturn.processed_at >= start, PharmacyRetailReturn.processed_at < end)

    if facility_id:
        billed = billed.where(Visit.facility_id == facility_id)
        credited = credited.where(Visit.facility_id == facility_id)
        retail_billed = retail_billed.where(PharmacyRetailInvoice.facility_id == facility_id)
        retail_returns = retail_returns.where(PharmacyRetailReturn.facility_id == facility_id)

    base = union_all(billed, credited, retail_billed, retail_returns).subquery()
    sums = (func.coalesce(func.sum(base.c.discount), 0), func.coalesce(func.sum(base.c.tax), 0),
            func.coalesce(func.sum(base.c.billed), 0), func.coalesce(func.sum(base.c.credited), 0))

    def row(discount, tax_, billed_, credited_):
        billed_, credited_ = _money(billed_), _money(credited_)
        return {"discount": _money(discount), "tax": _money(tax_), "billed": billed_,
                "credited": credited_, "net": billed_ - credited_}

    async def grouped(key, name):
        rows = (await session.execute(select(key, name, *sums).group_by(key, name))).all()
        out = [{"key": k, "name": n, **row(*rest)} for k, n, *rest in rows]
        return sorted(out, key=lambda r: (-r["net"], r["name"]))

    totals = row(*(await session.execute(select(*sums))).one())
    return {
        "totals": totals,
        "by_department": await grouped(base.c.dept_key, base.c.dept_name),
        "by_doctor": await grouped(base.c.doctor_key, base.c.doctor_name),
        "by_service": await grouped(base.c.service_key, base.c.service_name),
    }


# ── Collections ─────────────────────────────────────────────────────────────

async def collections(session: AsyncSession, *, start: datetime, end: datetime,
                      facility_id: uuid.UUID | None = None) -> dict[str, Any]:
    hospital = (select(Payment.payment_method, func.sum(Payment.amount), func.count())
                .where(Payment.status == "captured", Payment.paid_at >= start, Payment.paid_at < end))
    refunds = select(func.coalesce(func.sum(Refund.amount), 0)).where(
        Refund.status == "completed", Refund.refunded_at >= start, Refund.refunded_at < end)
    retail = (select(PharmacyRetailPayment.payment_method, func.sum(PharmacyRetailPayment.amount), func.count())
              .join(PharmacyRetailInvoice, PharmacyRetailInvoice.id == PharmacyRetailPayment.invoice_id)
              .where(PharmacyRetailPayment.paid_at >= start, PharmacyRetailPayment.paid_at < end))
    retail_refunds = select(func.coalesce(func.sum(PharmacyRetailReturn.refund_amount), 0)).where(
        PharmacyRetailReturn.processed_at >= start, PharmacyRetailReturn.processed_at < end)
    if facility_id:
        hospital = (hospital.join(Invoice, Invoice.id == Payment.invoice_id).join(Visit, Visit.id == Invoice.visit_id)
                    .where(Visit.facility_id == facility_id))
        refunds = (refunds.join(Invoice, Invoice.id == Refund.invoice_id).join(Visit, Visit.id == Invoice.visit_id)
                   .where(Visit.facility_id == facility_id))
        retail = retail.where(PharmacyRetailInvoice.facility_id == facility_id)
        retail_refunds = retail_refunds.where(PharmacyRetailReturn.facility_id == facility_id)

    modes: dict[str, dict[str, Any]] = {}
    for source, stmt, method_col in (("hospital", hospital, Payment.payment_method),
                                     ("pharmacy_counter", retail, PharmacyRetailPayment.payment_method)):
        for method, amount, count in (await session.execute(stmt.group_by(method_col))).all():
            entry = modes.setdefault(method.lower(), {"mode": method.lower(), "hospital": ZERO,
                                                      "pharmacy_counter": ZERO, "count": 0})
            entry[source] += _money(amount)
            entry["count"] += count
    taken, returned = await prepayments.taken_and_returned(session, start, end, facility_id)   # HMS-R047: on no bill
    for _, method, amount, count in taken:
        entry = modes.setdefault(method.lower(), {"mode": method.lower(), "hospital": ZERO, "pharmacy_counter": ZERO, "count": 0})
        entry["hospital"] += _money(amount)
        entry["count"] += count
    by_mode = []
    for entry in modes.values():
        entry["total"] = entry["hospital"] + entry["pharmacy_counter"]
        by_mode.append(entry)
    by_mode.sort(key=lambda e: (-e["total"], e["mode"]))

    collected_hospital = sum((e["hospital"] for e in by_mode), ZERO)
    collected_counter = sum((e["pharmacy_counter"] for e in by_mode), ZERO)
    refunded_hospital = _money(await session.scalar(refunds)) + sum((_money(amount) for _, amount in returned), ZERO)
    refunded_counter = _money(await session.scalar(retail_refunds))
    collected = collected_hospital + collected_counter
    refunded = refunded_hospital + refunded_counter
    return {
        "by_mode": by_mode,
        "collected": {"hospital": collected_hospital, "pharmacy_counter": collected_counter, "total": collected},
        "refunded": {"hospital": refunded_hospital, "pharmacy_counter": refunded_counter, "total": refunded},
        "net": collected - refunded,
    }


# ── Appointment no-shows ────────────────────────────────────────────────────

async def no_shows(session: AsyncSession, *, start: datetime, end: datetime,
                   facility_id: uuid.UUID | None = None) -> dict[str, Any]:
    conditions = [Appointment.slot_time >= start, Appointment.slot_time < end,
                  Appointment.status.not_in(("held", "cancelled"))]
    if facility_id:
        conditions.append(Appointment.facility_id == facility_id)
    base = (select(cast(Appointment.doctor_id, String).label("doctor_key"),
                   func.coalesce(Doctor.full_name, "Unassigned").label("doctor_name"),
                   Appointment.channel.label("channel"), Appointment.status.label("status"))
            .select_from(Appointment).outerjoin(Doctor, Doctor.id == Appointment.doctor_id)
            .where(*conditions)).subquery()
    counts = (func.count(),
              func.count().filter(base.c.status.in_(ATTENDED)),
              func.count().filter(base.c.status == "no_show"),
              func.count().filter(base.c.status.in_(PENDING)))

    def row(booked, attended, no_show, pending):
        outcome = attended + no_show
        rate = (Decimal(no_show * 100) / outcome).quantize(Decimal("0.1")) if outcome else None
        return {"booked": booked, "attended": attended, "no_show": no_show, "pending": pending,
                "no_show_rate": rate}

    async def grouped(key, name):
        rows = (await session.execute(select(key, name, *counts).group_by(key, name).order_by(name))).all()
        return [{"key": k, "name": n, **row(*rest)} for k, n, *rest in rows]

    return {
        "totals": row(*(await session.execute(select(*counts))).one()),
        "by_doctor": await grouped(base.c.doctor_key, base.c.doctor_name),
        "by_channel": await grouped(base.c.channel, base.c.channel),
    }


# ── Vitals skipped ──────────────────────────────────────────────────────────

async def vitals_skipped(session: AsyncSession, *, start: datetime, end: datetime,
                         facility_id: uuid.UUID | None = None) -> dict[str, Any]:
    seen_at = func.coalesce(Visit.registered_at, Visit.created_at)
    conditions = [seen_at >= start, seen_at < end, Visit.status != VisitStatus.CANCELLED.value]
    if facility_id:
        conditions.append(Visit.facility_id == facility_id)
    skipped = Visit.vitals_skipped_at.is_not(None)
    later = select(Vitals.id).where(Vitals.visit_id == Visit.id, Vitals.status == "completed").correlate(Visit).exists()
    base = (
        select(cast(Visit.department_id, String).label("dept_key"),
               func.coalesce(Department.name, "Unassigned").label("dept_name"),
               cast(Visit.vitals_skipped_by, String).label("by_key"),
               func.coalesce(User.full_name, "Unknown").label("by_name"),
               Visit.vitals_skip_reason.label("reason"),
               case((skipped, 1), else_=0).label("skipped"),
               case((and_(skipped, later), 1), else_=0).label("later"))
        .select_from(Visit)
        .outerjoin(Department, Department.id == Visit.department_id)
        .outerjoin(User, User.id == Visit.vitals_skipped_by)
        .where(*conditions)
    ).subquery()
    counts = (func.count(), func.coalesce(func.sum(base.c.skipped), 0), func.coalesce(func.sum(base.c.later), 0))

    def share(visits: int, count: int) -> Decimal | None:
        return (Decimal(count * 100) / visits).quantize(Decimal("0.1")) if visits else None

    async def grouped(key, name, *where):
        rows = (await session.execute(select(key, name, *counts).where(*where).group_by(key, name)
                                      .order_by(counts[1].desc(), name))).all()
        return [{"key": k, "name": n, "visits": v, "skipped": int(s), "taken_later": int(t)} for k, n, v, s, t in rows]

    visits, count, taken = (await session.execute(select(*counts))).one()
    only = base.c.skipped == 1
    return {
        "visits": visits, "skipped": int(count), "taken_later": int(taken), "share": share(visits, int(count)),
        "by_department": [{**row, "share": share(row["visits"], row["skipped"])}
                          for row in await grouped(base.c.dept_key, base.c.dept_name)],
        "by_person": await grouped(base.c.by_key, base.c.by_name, only),
        "by_reason": [{**row, "name": REASONS.get(row["key"], row["key"])}
                      for row in await grouped(base.c.reason, base.c.reason, only)],
    }
