"""A-14: invoice lines with GST breakup, and the visit's consolidated bill.

Line arithmetic (all ``Decimal``, rounded half-up to the paisa per line; invoice totals are plain sums of the
rounded line values, so they always reconcile with the lines):

* gross = qty × rate; discount ≤ gross; net = gross − discount.
* Tax-exclusive line (tariff services): taxable = net; each half of GST = round(taxable × rate / 200).
* Tax-inclusive line (pharmacy MRP): the patient pays ``net``; taxable = round(net × 100 / (100 + rate)),
  the tax is worked out on that taxable value and any rounding paisa stays in the taxable value, so
  ``taxable + tax == net`` exactly.
* Intra-state supply (the default for OPD) splits GST into equal CGST and SGST; an inter-state line charges the
  full rate as IGST.

Invoice header: ``subtotal = Σ (taxable + discount)``, ``discount = Σ discount``, ``tax = Σ (cgst + sgst + igst)``,
``total = Σ line total`` — so ``total == subtotal − discount + tax`` always holds.

Visit bill: one open bill (``source = 'visit'``) per visit collects consultation, lab and procedure lines. It is
found or created under a row lock on the visit, and a partial unique index backs that up. Adding a line to a bill
that was already paid reopens it (``partially_paid`` or ``pending``) for the balance.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.invoice import (
    CLOSED_INVOICE_STATUSES,
    VISIT_BILL_SOURCE,
    Invoice,
    InvoiceLine,
    invoice_status_for_payment,
)
from app.models.tenant.visit import Visit
from app.services.patient_routing import follow_bill

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def d(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def q(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class LineInput:
    description: str
    rate: Decimal
    qty: Decimal = Decimal("1")
    discount: Decimal = ZERO
    gst_rate: Decimal = ZERO
    hsn_sac: str | None = None
    service_id: uuid.UUID | None = None
    source: str = "other"
    source_ref: str | None = None
    tax_inclusive: bool = False
    interstate: bool = False
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LineAmounts:
    qty: Decimal
    rate: Decimal
    discount: Decimal
    taxable_value: Decimal
    gst_rate: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total: Decimal


def compute_line(line: LineInput) -> LineAmounts:
    qty, rate, discount, gst_rate = d(line.qty), q(d(line.rate)), q(d(line.discount)), d(line.gst_rate)
    if qty <= 0:
        raise ValueError("Line quantity must be positive")
    if rate < 0 or discount < 0:
        raise ValueError("Line rate and discount cannot be negative")
    if gst_rate < 0 or gst_rate > 100:
        raise ValueError("GST rate must be between 0 and 100")
    gross = q(qty * rate)
    if discount > gross:
        raise ValueError("Line discount cannot exceed the line amount")
    net = gross - discount
    if line.tax_inclusive:
        taxable = q(net * 100 / (100 + gst_rate))
    else:
        taxable = net
    if line.interstate:
        cgst = sgst = ZERO
        igst = q(taxable * gst_rate / 100)
    else:
        cgst = sgst = q(taxable * gst_rate / 200)
        igst = ZERO
    if line.tax_inclusive:
        taxable = net - cgst - sgst - igst
    total = taxable + cgst + sgst + igst
    return LineAmounts(qty=qty, rate=rate, discount=discount, taxable_value=taxable, gst_rate=q(gst_rate),
                       cgst=cgst, sgst=sgst, igst=igst, total=total)


def allocate_discount(lines: list[LineInput], discount: Decimal) -> None:
    """Spread a bill-level discount over ``lines`` in proportion to their gross (largest remainder, to the paisa),
    so GST is charged on the discounted value."""
    discount = q(d(discount))
    if discount < 0:
        raise ValueError("Discount cannot be negative")
    if discount == 0 or not lines:
        return
    gross = [q(d(li.qty) * q(d(li.rate))) - q(d(li.discount)) for li in lines]
    total = sum(gross, ZERO)
    if discount > total:
        raise ValueError("Discount cannot exceed subtotal")
    paise = int(discount * 100)
    shares = [(g * paise / total) if total else Decimal(0) for g in gross]
    floors = [int(s) for s in shares]
    rest = paise - sum(floors)
    order = sorted(range(len(lines)), key=lambda i: (shares[i] - floors[i]), reverse=True)
    for i in order[:rest]:
        floors[i] += 1
    for li, share in zip(lines, floors):
        li.discount = q(d(li.discount)) + Decimal(share) / 100


def _mirror(line: InvoiceLine) -> dict[str, Any]:
    """Legacy ``invoices.line_items`` entry for a line (floats, as older clients expect)."""
    return {
        **(line.details or {}),
        "line_no": line.line_no,
        "description": line.description,
        "amount": float(line.total),
        "source": line.source,
        "service_id": str(line.service_id) if line.service_id else None,
        "hsn_sac": line.hsn_sac,
        "qty": float(line.qty),
        "rate": float(line.rate),
        "discount": float(line.discount),
        "taxable_value": float(line.taxable_value),
        "gst_rate": float(line.gst_rate),
        "cgst": float(line.cgst),
        "sgst": float(line.sgst),
        "igst": float(line.igst),
        "total": float(line.total),
    }


async def invoice_lines(session: AsyncSession, invoice_id: uuid.UUID) -> list[InvoiceLine]:
    return list((await session.execute(
        select(InvoiceLine).where(InvoiceLine.invoice_id == invoice_id).order_by(InvoiceLine.line_no)
    )).scalars().all())


def _apply_totals(invoice: Invoice, lines: Iterable[InvoiceLine]) -> None:
    lines = list(lines)
    discount = sum((d(li.discount) for li in lines), ZERO)
    tax = sum((d(li.cgst) + d(li.sgst) + d(li.igst) for li in lines), ZERO)
    total = sum((d(li.total) for li in lines), ZERO)
    invoice.subtotal = sum((d(li.taxable_value) for li in lines), ZERO) + discount
    invoice.discount = discount
    invoice.tax = tax
    invoice.total = total
    invoice.line_items = [_mirror(li) for li in lines]
    paid = d(invoice.paid_amount)
    if invoice.status in CLOSED_INVOICE_STATUSES:
        return
    if paid > 0:
        invoice.status = invoice_status_for_payment(total, paid)
    elif invoice.status == "paid" and total > 0:
        invoice.status = "pending"  # a ₹0 bill (e.g. waived follow-up) that now has charges


async def _name_services(session: AsyncSession, items: list[LineInput]) -> None:
    """HMS-R043: a bill line keeps the code of its service as it was when it was charged."""
    from app.models.tenant.tariff import Service

    ids = {i.service_id for i in items if i.service_id and "service_code" not in i.details}
    if ids:
        codes = dict((await session.execute(select(Service.id, Service.code).where(Service.id.in_(ids)))).all())
        for item in items:
            if item.service_id in codes:
                item.details = {**item.details, "service_code": codes[item.service_id]}


async def add_lines(session: AsyncSession, invoice: Invoice, inputs: list[LineInput]) -> list[InvoiceLine]:
    """Append lines to ``invoice`` (its id must be set) and recompute its totals and status."""
    if invoice.status in CLOSED_INVOICE_STATUSES:
        raise ValueError(f"Invoice is {invoice.status}")
    await _name_services(session, inputs)
    existing = await invoice_lines(session, invoice.id) if invoice.id is not None else []
    next_no = max((li.line_no for li in existing), default=0) + 1
    added: list[InvoiceLine] = []
    for offset, item in enumerate(inputs):
        amounts = compute_line(item)
        line = InvoiceLine(
            id=uuid.uuid4(), invoice_id=invoice.id, line_no=next_no + offset, source=item.source,
            source_ref=item.source_ref, service_id=item.service_id, description=item.description[:300],
            hsn_sac=item.hsn_sac, qty=amounts.qty, rate=amounts.rate, discount=amounts.discount,
            taxable_value=amounts.taxable_value, gst_rate=amounts.gst_rate, cgst=amounts.cgst, sgst=amounts.sgst,
            igst=amounts.igst, total=amounts.total, tax_inclusive=item.tax_inclusive, details=item.details or None,
        )
        session.add(line)
        added.append(line)
    _apply_totals(invoice, existing + added)
    await session.flush()
    await follow_bill(session, invoice)   # HMS-R007: new charges reopen a paid bill
    return added


async def replace_line(session: AsyncSession, invoice: Invoice, line: InvoiceLine, item: LineInput) -> None:
    """HMS-R011: charge ``item`` in place of ``line`` (same line number) and recompute the bill's totals and status."""
    if invoice.status in CLOSED_INVOICE_STATUSES:
        raise ValueError(f"Invoice is {invoice.status}")
    await _name_services(session, [item])
    a = compute_line(item)
    line.source, line.source_ref, line.service_id = item.source, item.source_ref, item.service_id
    line.description, line.hsn_sac, line.details = item.description[:300], item.hsn_sac, item.details or None
    line.qty, line.rate, line.discount, line.taxable_value, line.gst_rate = a.qty, a.rate, a.discount, a.taxable_value, a.gst_rate
    line.cgst, line.sgst, line.igst, line.total, line.tax_inclusive = a.cgst, a.sgst, a.igst, a.total, item.tax_inclusive
    await session.flush()
    _apply_totals(invoice, await invoice_lines(session, invoice.id))
    await session.flush()
    await follow_bill(session, invoice)


async def open_visit_bill(session: AsyncSession, visit: Visit, *, uhid: str | None = None,
                          create: bool = True, source: str = VISIT_BILL_SOURCE) -> Invoice | None:
    """The visit's open consolidated bill (or with ``source`` its lab bill, HMS-R044), created (status ``draft``)
    when there is none and ``create`` is set.

    Locks the visit row first so two concurrent callers cannot both create a bill.
    """
    await session.execute(select(Visit.id).where(Visit.id == visit.id).with_for_update())
    bill = await session.scalar(select(Invoice).where(
        Invoice.visit_id == visit.id,
        Invoice.source == source,
        Invoice.status.not_in(CLOSED_INVOICE_STATUSES),
    ).with_for_update())
    if bill is not None or not create:
        return bill
    bill = Invoice(id=uuid.uuid4(), visit_id=visit.id, uhid=uhid or visit.uhid, source=source,
                   line_items=[], subtotal=ZERO, discount=ZERO, tax=ZERO, total=ZERO, paid_amount=ZERO,
                   status="draft")
    session.add(bill)
    await session.flush()
    return bill


async def visit_has_line(session: AsyncSession, visit_id: uuid.UUID, source: str, source_ref_prefix: str) -> bool:
    """Whether any live invoice of the visit already carries a ``source`` line whose ref starts with the prefix."""
    found = await session.scalar(select(func.count()).select_from(InvoiceLine).join(
        Invoice, Invoice.id == InvoiceLine.invoice_id,
    ).where(
        Invoice.visit_id == visit_id,
        Invoice.status.not_in(CLOSED_INVOICE_STATUSES),
        InvoiceLine.source == source,
        InvoiceLine.source_ref.like(f"{source_ref_prefix}%"),
    ))
    return bool(found)


@dataclass(frozen=True)
class Cover:
    """What a check-up package or a health card takes off a consultation fee (HMS-R053)."""
    discount: Decimal
    note: str           # on the bill, such as "part of Basic check-up" or "Gold card, 20% off"
    method: str         # package | card: how a bill with nothing left to pay was settled


async def consultation_line(session: AsyncSession, doctor, fee: Decimal, *, waived: bool = False, cover: Cover | None = None) -> LineInput:
    """The consultation charge for ``doctor`` at ``fee`` (from the tariff), with the service's SAC and GST rate.
    ``cover``: the package or health card that pays for it, or for part of it."""
    from app.models.tenant.tariff import Service
    from app.services.tariff import DEFAULT_SAC

    service = await session.scalar(select(Service).where(Service.doctor_id == doctor.id))
    fee = q(d(fee))
    description = (f"Consultation — Dr. {doctor.full_name} ({cover.note})" if cover
                   else f"Follow-up Consultation — Dr. {doctor.full_name} (fee waived)" if waived
                   else f"Consultation Fee — Dr. {doctor.full_name}")
    return LineInput(description=description, rate=fee, discount=fee if waived else min(q(cover.discount), fee) if cover else ZERO,
                     gst_rate=d(service.gst_rate) if service else ZERO,
                     hsn_sac=service.sac_hsn if service else DEFAULT_SAC,
                     service_id=service.id if service else None, source="consultation",
                     source_ref=f"consultation:{doctor.id}", details={"cover": cover.note, "covered_by": cover.method} if cover else {})


async def registration_bill(session: AsyncSession, visit: Visit, doctor, fee: Decimal, *, waive_fee: bool,
                            uhid: str | None, now: datetime) -> Invoice | None:
    """Open the visit bill at registration/check-in with the consultation line.

    A fee to collect leaves the bill ``draft`` for payment; a waived follow-up records the fee as a full discount
    and the ₹0 bill as paid (``payment_method = 'follow_up'``), and so does a consultation that a check-up
    package or a health card of the patient pays for (``'package'``, ``'card'``, HMS-R053). No fee and no waiver: no bill yet.
    What the patient paid while booking goes on it (HMS-R047); what it does not take is returned.
    """
    from app.services import covers
    from app.services.prepayments import use_for_visit
    fee = q(d(fee))
    if doctor is None or fee <= 0:
        await use_for_visit(session, visit, None)
        return None
    bill = await open_visit_bill(session, visit, uhid=uhid)
    cover = None if waive_fee else await covers.use(session, visit, doctor, fee)
    await add_lines(session, bill, [await consultation_line(session, doctor, fee, waived=waive_fee, cover=cover)])
    visit.billing_started_at = now
    if d(bill.total) == 0:
        bill.status = "paid"
        bill.payment_method = cover.method if cover else "follow_up"
        bill.paid_at = now
        visit.billing_completed_at = now
    await use_for_visit(session, visit, bill)
    return bill


PHARMACY_DETAIL_KEYS = ("dispense_item_id", "allocation_id", "prescription_item_id", "name", "mfr", "batch", "expiry", "mrp",
                        "gst_pct", "dis_pct")


async def pharmacy_line_inputs(session: AsyncSession, li_dicts: list[dict[str, Any]], dispense_items) -> list[LineInput]:
    """Tax-inclusive (MRP) lines for server-resolved pharmacy billing lines, with the product's HSN code."""
    from app.models.tenant.medicine_product import MedicineProduct

    items = {str(item.id): item for item in dispense_items}
    inputs: list[LineInput] = []
    for li in li_dicts:
        item = items.get(str(li.get("dispense_item_id")))
        product_id = (item.dispensed_medicine_product_id or item.prescribed_medicine_product_id) if item else None
        product = await session.get(MedicineProduct, product_id) if product_id else None
        inputs.append(LineInput(
            description=str(li.get("name") or "Medicine"), qty=d(li.get("qty", 1)), rate=d(li.get("mrp", 0)),
            gst_rate=d(li.get("gst_pct", 0)), hsn_sac=product.hsn_code if product else None, source="pharmacy",
            source_ref=li.get("allocation_id") or li.get("dispense_item_id"), tax_inclusive=True,  # one line per batch (HMS-R014)
            details={k: li[k] for k in PHARMACY_DETAIL_KEYS if k in li},
        ))
    return inputs


def gst_summary(lines: Iterable[InvoiceLine]) -> list[dict[str, Decimal]]:
    """Taxable value and tax per GST rate, as printed under a GST invoice."""
    rows: dict[Decimal, dict[str, Decimal]] = {}
    for li in lines:
        row = rows.setdefault(d(li.gst_rate), {"gst_rate": d(li.gst_rate), "taxable_value": ZERO, "cgst": ZERO,
                                               "sgst": ZERO, "igst": ZERO})
        for key in ("taxable_value", "cgst", "sgst", "igst"):
            row[key] += d(getattr(li, key))
    return [rows[k] for k in sorted(rows)]


async def visit_statement(session: AsyncSession, visit_id: uuid.UUID) -> dict[str, Any]:
    invoices = list((await session.execute(select(Invoice).where(
        Invoice.visit_id == visit_id, Invoice.status.not_in(CLOSED_INVOICE_STATUSES),
    ).order_by((Invoice.source == VISIT_BILL_SOURCE).desc(), Invoice.created_at))).scalars().all())
    out, all_lines = [], []
    for inv in invoices:
        lines = await invoice_lines(session, inv.id)
        all_lines.extend(lines)
        out.append({"id": inv.id, "source": inv.source, "status": inv.status, "receipt_number": inv.receipt_number,
                    "total": d(inv.total), "paid_amount": d(inv.paid_amount),
                    "refunded_amount": d(inv.refunded_amount), "balance": inv.balance,
                    "lines": lines})
    total = sum((i["total"] for i in out), ZERO)
    paid = sum((i["paid_amount"] for i in out), ZERO)
    return {
        "visit_id": visit_id, "invoices": out,
        "subtotal": sum((d(inv.subtotal) for inv in invoices), ZERO),
        "discount": sum((d(inv.discount) for inv in invoices), ZERO),
        "tax": sum((d(inv.tax) for inv in invoices), ZERO),
        "total": total, "paid_amount": paid,
        "refunded_amount": sum((i["refunded_amount"] for i in out), ZERO), "balance": sum((i["balance"] for i in out), ZERO),
        "gst_summary": gst_summary(all_lines),
    }


def http_error(exc: ValueError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


__all__ = [
    "Cover",
    "LineAmounts", "LineInput", "add_lines", "allocate_discount", "compute_line", "consultation_line", "d",
    "http_error", "invoice_lines", "open_visit_bill", "pharmacy_line_inputs", "q", "registration_bill", "visit_has_line", "gst_summary", "visit_statement",
]
