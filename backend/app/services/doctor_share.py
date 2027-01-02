"""A-32 (HMS-R053): what consultants get of the fees. Resident doctors get nothing. Rules given by the hospital, 1 January 2027.

* **Consultations**: the full fees go to the doctor until they reach the doctor's fixed amount of the month. Of every fee after
  that the hospital keeps its part, an amount or a percentage. Where the fixed amount is guaranteed, a month whose fees do not
  reach it is filled up to it. Example: 50,000 a month, fee 1,000, hospital 250: 50 patients in full, then 750 each.
* **Procedures** the doctor did: an amount or a percentage set for the procedure, on top.
* **A consultation inside a check-up package**: a fixed amount, or the doctor's usual fee less a percentage, as set for the package.
  It counts towards the fixed amount of the month, and the hospital keeps no further part of it (answers of 2 January 2027).
* Never a lab test or medicine the doctor ordered (code of medical ethics, 6.4).

The **full fee** counts: the price without GST and before any discount, also of a health card. A charge counts in the month in
which both the work is done and the patient has paid what was asked; a free follow-up and a fee waived in full never do. A charge
credited in full later is taken back in that month, by what it had brought; a partial refund is the hospital's. It counts for the doctor who completed
the consultation, also after a hand-over. Closed months stay as they are.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.engine import tenant_schema_var
from app.models.tenant.doctor import Doctor
from app.models.tenant.doctor_share import DoctorShareEntry, DoctorShareMonth, DoctorShareTerms, ProcedureShare
from app.models.tenant.invoice import CreditNote, CreditNoteLine, Invoice, InvoiceLine, Payment
from app.models.tenant.package import PatientPackage, PatientPackagePart
from app.models.tenant.procedure_order import ProcedureOrder
from app.models.tenant.specialist_opinion import SpecialistOpinion
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit, VisitStatus
from app.services import tariff
from app.services.audit_service import record_audit
from app.services.doctor_availability_service import tenant_timezone
from app.services.hospital_day import hospital_today
from app.services.invoice_lines import ZERO, d, q

DONE = (VisitStatus.CONSULTATION_COMPLETED.value, VisitStatus.CLOSED.value)
# A payment can carry an earlier day than the one it was recorded on (paid online while booking, a late message of Razorpay).
LATE = timedelta(days=62)
KINDS = ("consultation", "procedure", "package", "fixed")
TOWARDS_FIXED = ("consultation", "package")      # these count towards the fixed amount of the month; procedures come on top
NOTHING = "none"    # counted for a doctor without a share: kept with the month, so that later terms do not pay it; shown nowhere


@dataclass(frozen=True)
class Item:
    """One charge that a doctor can earn from."""
    kind: str
    ref: uuid.UUID
    line: InvoiceLine
    doctor_id: uuid.UUID
    visit_id: uuid.UUID
    day: date
    description: str
    done_at: datetime
    brings: Decimal = ZERO      # package: what the doctor gets


def first_of(day: date) -> date:
    return day.replace(day=1)


def next_month(month: date) -> date:
    return (month + timedelta(days=32)).replace(day=1)


# ── what was agreed ──────────────────────────────────────────────────────────

async def _by_owner(session: AsyncSession, model, owner) -> dict[uuid.UUID, list]:
    found = defaultdict(list)
    for row in await session.scalars(select(model).order_by(model.effective_from)):
        found[getattr(row, owner)].append(row)
    return found


def _in_force(rows: list, month: date):
    return next((r for r in reversed(rows) if r.effective_from <= month), None)


async def terms(session: AsyncSession) -> list[dict]:
    """Every active doctor with this month's terms and the later ones, and doctors who left but have terms."""
    month, own = first_of(await hospital_today(session)), await _by_owner(session, DoctorShareTerms, "doctor_id")
    return [{"doctor_id": doctor.id, "doctor_name": doctor.full_name, "specialization": doctor.specialization,
             "current": _in_force(own.get(doctor.id, []), month), "later": [r for r in own.get(doctor.id, []) if r.effective_from > month]}
            for doctor in await session.scalars(select(Doctor).order_by(Doctor.full_name, Doctor.id)) if doctor.is_active or doctor.id in own]


async def procedures(session: AsyncSession) -> list[dict]:
    month, own = first_of(await hospital_today(session)), await _by_owner(session, ProcedureShare, "service_id")
    return [{"service_id": service.id, "name": service.name, "code": service.code,
             "current": _in_force(own.get(service.id, []), month), "later": [r for r in own.get(service.id, []) if r.effective_from > month]}
            for service in await session.scalars(select(Service).where(Service.category == "procedure").order_by(Service.name, Service.id))
            if service.is_active or service.id in own]


async def _last_closed(session: AsyncSession) -> date | None:
    return await session.scalar(select(func.max(DoctorShareMonth.month)))


async def _save(session: AsyncSession, model, owner: dict, effective_from: date, values: dict, resource: str, current_user: dict):
    """One row per month; the owner's row is locked by the caller, so that two changes at once give one."""
    closed = await _last_closed(session)
    if closed is not None and effective_from <= closed:
        raise HTTPException(status_code=409, detail=f"{closed:%B %Y} is closed. A change can start in {next_month(closed):%B %Y} or later")
    [(key, owner_id)] = owner.items()
    row = await session.scalar(select(model).where(getattr(model, key) == owner_id, model.effective_from == effective_from))
    old = {k: str(getattr(row, k)) for k in values} if row else None
    if row is None:
        row = model(id=uuid.uuid4(), effective_from=effective_from, created_by=uuid.UUID(str(current_user["sub"])), **owner, **values)
        session.add(row)
    else:
        for name, value in values.items():
            setattr(row, name, value)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type=resource, resource_id=owner_id, old_value=old,
                 new_value={**{k: str(v) for k, v in values.items()}, "effective_from": str(effective_from)})
    await session.flush()
    return row


async def set_terms(session: AsyncSession, doctor_id: uuid.UUID, *, effective_from: date, current_user: dict, **values) -> DoctorShareTerms:
    if await session.scalar(select(Doctor.id).where(Doctor.id == doctor_id).with_for_update()) is None:
        raise HTTPException(status_code=404, detail="Doctor not found")
    return await _save(session, DoctorShareTerms, {"doctor_id": doctor_id}, effective_from, values, "doctor_share_terms", current_user)


async def set_procedure(session: AsyncSession, service_id: uuid.UUID, *, effective_from: date, current_user: dict, **values) -> ProcedureShare:
    if await session.scalar(select(Service.id).where(Service.id == service_id, Service.category == "procedure").with_for_update()) is None:
        raise HTTPException(status_code=404, detail="Procedure not found")
    return await _save(session, ProcedureShare, {"service_id": service_id}, effective_from, values, "procedure_share", current_user)


# ── which charges count ──────────────────────────────────────────────────────

async def _items(session: AsyncSession, zone, start: datetime, end: datetime) -> list[Item]:
    """The charges whose money or work changed between ``start`` and ``end``, with their doctor. Work that is not done gives none."""
    touched = or_(
        InvoiceLine.invoice_id.in_(select(Payment.invoice_id).where(Payment.paid_at >= start, Payment.paid_at < end)),
        InvoiceLine.invoice_id.in_(select(CreditNote.invoice_id).where(CreditNote.created_at >= start, CreditNote.created_at < end)))
    completed = func.coalesce(Visit.consultation_completed_at, Visit.updated_at)
    found: list[Item] = []

    def add(kind, ref, line, doctor_id, visit: Visit, description, done_at, brings=ZERO):
        seen = (visit.registered_at or visit.created_at).astimezone(zone).date()
        found.append(Item(kind, ref, line, doctor_id, visit.id, seen, description, done_at, brings))

    def during(moment):
        return or_(touched, and_(moment >= start, moment < end))

    for line, visit, moment in (await session.execute(
            select(InvoiceLine, Visit, completed).join(Invoice, Invoice.id == InvoiceLine.invoice_id).join(Visit, Visit.id == Invoice.visit_id)
            .outerjoin(SpecialistOpinion, SpecialistOpinion.invoice_line_id == InvoiceLine.id)
            .where(InvoiceLine.source == "consultation", or_(InvoiceLine.total > 0, InvoiceLine.details["covered_by"].astext == "card"),
                   Invoice.status != "cancelled", SpecialistOpinion.id.is_(None), Visit.status.in_(DONE),
                   Visit.doctor_id.is_not(None), during(completed)))).all():
        add("consultation", line.id, line, visit.doctor_id, visit, line.description, moment)
    for line, visit, opinion in (await session.execute(
            select(InvoiceLine, Visit, SpecialistOpinion).join(SpecialistOpinion, SpecialistOpinion.invoice_line_id == InvoiceLine.id)
            .join(Visit, Visit.id == SpecialistOpinion.visit_id)
            .where(InvoiceLine.total > 0, SpecialistOpinion.signed_at.is_not(None), SpecialistOpinion.to_doctor_id.is_not(None),
                   during(SpecialistOpinion.signed_at)))).all():
        add("consultation", line.id, line, opinion.to_doctor_id, visit, line.description, opinion.signed_at)
    for line, visit, order, doctor_id in (await session.execute(
            select(InvoiceLine, Visit, ProcedureOrder, Doctor.id).join(ProcedureOrder, ProcedureOrder.invoice_line_id == InvoiceLine.id)
            .join(Visit, Visit.id == ProcedureOrder.visit_id).join(Doctor, Doctor.user_id == ProcedureOrder.performed_by)
            .where(InvoiceLine.source == "procedure", InvoiceLine.total > 0, InvoiceLine.service_id.is_not(None), ProcedureOrder.status == "DONE",
                   during(ProcedureOrder.performed_at)))).all():
        add("procedure", line.id, line, doctor_id, visit, line.description, order.performed_at)
    for line, visit, part, sold, doctor, moment in (await session.execute(
            select(InvoiceLine, Visit, PatientPackagePart, PatientPackage, Doctor, completed)
            .join(PatientPackage, PatientPackage.invoice_line_id == InvoiceLine.id)
            .join(PatientPackagePart, PatientPackagePart.patient_package_id == PatientPackage.id).join(Visit, Visit.id == PatientPackagePart.visit_id)
            .join(Doctor, Doctor.id == Visit.doctor_id)
            .where(or_(PatientPackage.doctor_amount > 0, PatientPackage.doctor_less.is_not(None)), PatientPackagePart.kind == "consultation",
                   Visit.status.in_(DONE), during(completed)))).all():
        brings = d(sold.doctor_amount)
        if sold.doctor_less is not None:
            usual = await tariff.consultation_fee(session, doctor, rate_plan_id=visit.rate_plan_id, facility_id=visit.facility_id,
                                                  on=(visit.registered_at or visit.created_at).astimezone(zone).date())
            brings = q(d(usual) * (100 - d(sold.doctor_less)) / 100)
        add("package", part.id, line, visit.doctor_id, visit, f"{sold.name}: {part.name}", moment, brings)
    return found


async def _ledger(session: AsyncSession, lines: Iterable[InvoiceLine]) -> dict:
    """Per bill line: what comes before it on the bill, and the dated payments and credits."""
    ids = {line.id for line in lines}
    if not ids:
        return {}
    own, other = aliased(InvoiceLine), aliased(InvoiceLine)
    before = select(func.coalesce(func.sum(other.total), 0)).where(
        other.invoice_id == own.invoice_id, other.line_no < own.line_no).correlate(own).scalar_subquery()
    rows = (await session.execute(select(own.id, own.invoice_id, before).where(own.id.in_(ids)))).all()
    payments, credits = defaultdict(list), defaultdict(list)
    for invoice_id, at, amount in (await session.execute(select(Payment.invoice_id, Payment.paid_at, Payment.amount).where(
            Payment.invoice_id.in_({invoice_id for _, invoice_id, _ in rows}), Payment.status == "captured"))).all():
        payments[invoice_id].append((at, d(amount)))
    for line_id, at, amount in (await session.execute(select(CreditNoteLine.invoice_line_id, CreditNote.created_at, CreditNoteLine.total)
                                                      .join(CreditNote, CreditNote.id == CreditNoteLine.credit_note_id)
                                                      .where(CreditNoteLine.invoice_line_id.in_(ids)))).all():
        credits[line_id].append((at, d(amount)))
    return {line_id: (d(above), payments[invoice_id], credits[line_id]) for line_id, invoice_id, above in rows}


def _counts(item: Item, ledger: dict, moment: datetime) -> bool:
    """Done, paid (payments fill a bill from the top, as for lab tests) and not credited in full by ``moment``."""
    if item.done_at >= moment:
        return False
    total, (above, payments, credits) = d(item.line.total), ledger[item.line.id]
    if total == 0:              # a free consultation of a health card
        return True
    return sum((a for at, a in payments if at < moment), ZERO) >= above + total and sum((a for at, a in credits if at < moment), ZERO) < total


def full_fee(line: InvoiceLine) -> Decimal:
    """The price without GST, before any discount."""
    gross = d(line.qty) * d(line.rate)
    return q(gross * 100 / (100 + d(line.gst_rate)) if line.tax_inclusive else gross)


def split(own: DoctorShareTerms, fees: list[tuple[Decimal, bool]]) -> list[Decimal]:
    """The doctor's part of each consultation fee of a month, in this order. True: all of it is the doctor's (from a package)."""
    so_far, parts = ZERO, []
    for fee, whole in fees:
        so_far += fee
        if whole:
            parts.append(fee)
            continue
        beyond = min(max(so_far - own.monthly_amount, ZERO), fee)       # of this fee, after the fixed amount
        parts.append(fee - (q(beyond * own.hospital_part / 100) if own.hospital_kind == "percent" else min(own.hospital_part, beyond)))
    return parts


def earned(own: DoctorShareTerms, fees: list[tuple[Decimal, bool]]) -> Decimal:
    """Of all consultations of a month that is over, with what is added to reach the fixed amount."""
    found = sum(split(own, fees), ZERO)
    return max(found, own.monthly_amount) if own.guaranteed else found


def _charge(kind: str, fee, share) -> tuple[Decimal, bool]:
    return (d(share), True) if kind == "package" else (d(fee), False)


# ── a month ──────────────────────────────────────────────────────────────────

async def _taken_back(session: AsyncSession, entry: DoctorShareEntry, own: DoctorShareTerms, taken: set[uuid.UUID]) -> Decimal:
    """What a consultation of a closed month brought: that month with it, less without it. ``taken``: taken back just before it."""
    later = aliased(DoctorShareEntry)
    rows = (await session.execute(
        select(DoctorShareEntry.ref, DoctorShareEntry.kind, DoctorShareEntry.fee, DoctorShareEntry.share).where(
            DoctorShareEntry.month_id == entry.month_id, DoctorShareEntry.doctor_id == entry.doctor_id, DoctorShareEntry.kind.in_(TOWARDS_FIXED),
            DoctorShareEntry.sign > 0, ~select(later.id).join(DoctorShareMonth, DoctorShareMonth.id == later.month_id).where(
                later.ref == DoctorShareEntry.ref, later.sign < 0,
                DoctorShareMonth.month > select(DoctorShareMonth.month).where(DoctorShareMonth.id == entry.month_id).scalar_subquery()).exists())
        .order_by(DoctorShareEntry.day, DoctorShareEntry.ref))).all()
    kept = [(ref, _charge(kind, fee, share)) for ref, kind, fee, share in rows if ref not in taken]
    taken.add(entry.ref)
    return earned(own, [fee for _, fee in kept]) - earned(own, [fee for ref, fee in kept if ref != entry.ref])


async def month_entries(session: AsyncSession, month: date) -> list[DoctorShareEntry]:
    """The lines of a month that is not closed, worked out now (not saved). ``month`` is its first day."""
    _, zone = await tenant_timezone(session, tenant_schema_var.get())

    def at(day: date) -> datetime:
        return datetime.combine(day, time.min, tzinfo=zone).astimezone(timezone.utc)

    start, end = at(month), at(next_month(month))
    items = {i.ref: i for i in await _items(session, zone, start - LATE, end)}
    ledger = await _ledger(session, [i.line for i in items.values()])
    own_terms = await _by_owner(session, DoctorShareTerms, "doctor_id")
    agreed = {doctor_id: own for doctor_id, rows in own_terms.items()
              if (own := _in_force(rows, month)) is not None and own.is_consultant}
    prices = {service_id: _in_force(rows, month) for service_id, rows in (await _by_owner(session, ProcedureShare, "service_id")).items()}
    first, last = (await session.execute(select(func.min(DoctorShareMonth.month), func.max(DoctorShareMonth.month)))).one()
    months = dict((await session.execute(select(DoctorShareMonth.id, DoctorShareMonth.month))).all())
    settled: dict[uuid.UUID, DoctorShareEntry] = {}
    taken: set[uuid.UUID] = set()
    if last is not None and next_month(last) == month:      # else months between are open: compare with the day before
        if items:
            for entry in await session.scalars(select(DoctorShareEntry).join(DoctorShareMonth, DoctorShareMonth.id == DoctorShareEntry.month_id)
                                               .where(DoctorShareEntry.ref.in_(items)).order_by(DoctorShareMonth.month)):
                settled[entry.ref] = entry
        start = at(first)       # a charge that is on no statement yet did not count before the first one

    made: list[DoctorShareEntry] = []
    for item in sorted(items.values(), key=lambda i: (i.done_at, str(i.ref))):
        before = settled.get(item.ref)
        counted = before.sign > 0 if before is not None else _counts(item, ledger, start)
        sign = int(_counts(item, ledger, end)) - int(counted)
        if sign == 0:
            continue
        kind, doctor_id, fee, share = item.kind, item.doctor_id, ZERO if item.kind == "package" else full_fee(item.line), item.brings
        if item.kind == "procedure":
            part = prices.get(item.line.service_id)
            share = ZERO if part is None else q(fee * part.doctor_part / 100) if part.doctor_kind == "percent" else q(d(item.line.qty) * part.doctor_part)
        if sign < 0 and before is not None:
            kind, doctor_id, fee, share = before.kind, before.doctor_id, d(before.fee), d(before.share)
            if kind in TOWARDS_FIXED:
                share = await _taken_back(session, before, _in_force(own_terms[doctor_id], months[before.month_id]), taken)
        elif doctor_id not in agreed or (kind != "consultation" and share == 0):
            kind, fee, share = NOTHING, ZERO, ZERO
        made.append(DoctorShareEntry(id=uuid.uuid4(), doctor_id=doctor_id, kind=kind, sign=sign, ref=item.ref, visit_id=item.visit_id, day=item.day,
                                     description=item.description[:300], fee=sign * fee, share=sign * share))

    over = next_month(month) <= await hospital_today(session)
    working = set(await session.scalars(select(Doctor.id).where(Doctor.id.in_(agreed), Doctor.is_active.is_(True))))
    for doctor_id, own in agreed.items():
        # The same order as in _taken_back, so that a charge taken back later brings what it brought here.
        entries = sorted((e for e in made if e.doctor_id == doctor_id and e.kind in TOWARDS_FIXED and e.sign > 0), key=lambda e: (e.day, str(e.ref)))
        fees = [_charge(e.kind, e.fee, e.share) for e in entries]
        for entry, share in zip(entries, split(own, fees)):
            entry.share = share
        for entry in made:      # of a month that was not closed in HMS: as after the fixed amount
            if entry.doctor_id == doctor_id and entry.kind == "consultation" and entry.sign < 0 and entry.ref not in settled:
                entry.share = entry.fee + (q(-entry.fee * own.hospital_part / 100) if own.hospital_kind == "percent" else min(own.hospital_part, -entry.fee))
        missing = earned(own, fees) - sum((e.share for e in entries), ZERO)
        if over and missing > 0 and doctor_id in working:
            made.append(DoctorShareEntry(id=uuid.uuid4(), doctor_id=doctor_id, kind="fixed", sign=0, ref=None, visit_id=None, day=next_month(month) - timedelta(days=1),
                                         description="Added to reach the fixed amount of the month", fee=ZERO, share=missing))
    return sorted(made, key=lambda e: (e.kind == "fixed", e.day, e.description, str(e.ref)))


async def statement(session: AsyncSession, month: date, doctor_id: uuid.UUID | None = None, *, lines: bool = False) -> dict:
    """A month: totals per doctor, with ``lines`` also every charge. A closed month is read as it was closed."""
    closed = await session.scalar(select(DoctorShareMonth).where(DoctorShareMonth.month == month))
    if closed is not None:
        entries = list(await session.scalars(select(DoctorShareEntry).where(DoctorShareEntry.month_id == closed.id)
                                             .order_by(DoctorShareEntry.sign == 0, DoctorShareEntry.day, DoctorShareEntry.description, DoctorShareEntry.ref)))
    else:
        entries = await month_entries(session, month)
    entries = [e for e in entries if e.kind != NOTHING and doctor_id in (None, e.doctor_id)]
    names = dict((await session.execute(select(Doctor.id, Doctor.full_name).where(Doctor.id.in_({e.doctor_id for e in entries})))).all())
    doctors: dict[uuid.UUID, dict] = {}
    for e in entries:
        row = doctors.setdefault(e.doctor_id, {"doctor_id": e.doctor_id, "doctor_name": names[e.doctor_id], "patients": 0, "fees": ZERO,
                                               **dict.fromkeys(KINDS, ZERO), "share": ZERO})
        row[e.kind] += d(e.share)
        row["share"] += d(e.share)
        if e.kind == "consultation":
            row["patients"] += e.sign
            row["fees"] += d(e.fee)
    uhids = dict((await session.execute(select(Visit.id, Visit.uhid).where(Visit.id.in_({e.visit_id for e in entries})))).all()) if lines else {}
    return {"month": month, "closed_at": closed.closed_at if closed else None, "total": sum((r["share"] for r in doctors.values()), ZERO),
            "can_close": closed is None and await _may_close(session, month) is None,
            "doctors": sorted(doctors.values(), key=lambda r: r["doctor_name"]),
            "lines": [{"day": e.day, "uhid": uhids.get(e.visit_id), "description": e.description, "kind": e.kind, "fee": e.fee, "share": e.share}
                      for e in entries] if lines else []}


async def _may_close(session: AsyncSession, month: date) -> str | None:
    """Why this month cannot be closed now, or None."""
    if next_month(month) > await hospital_today(session):
        return "The month is not over yet"
    last = await _last_closed(session)
    if last is not None and month != next_month(last):
        return f"{month:%B %Y} is closed already" if month <= last else f"Close {next_month(last):%B %Y} first"
    return None


async def close(session: AsyncSession, month: date, expected_total: Decimal, current_user: dict) -> DoctorShareMonth:
    """Finance has checked the month: keep it as it is. ``expected_total`` is the total on the screen."""
    if (reason := await _may_close(session, month)) is not None:
        raise HTTPException(status_code=409, detail=reason)
    entries = await month_entries(session, month)
    total = sum((d(e.share) for e in entries), ZERO)
    if total != d(expected_total):
        raise HTTPException(status_code=409, detail="The amounts changed meanwhile. Check the statement again")
    row = DoctorShareMonth(id=uuid.uuid4(), month=month, total=total, closed_at=datetime.now(timezone.utc), closed_by=uuid.UUID(str(current_user["sub"])))
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:       # someone closed it at the same moment
        await session.rollback()
        raise HTTPException(status_code=409, detail=f"{month:%B %Y} is closed already") from exc
    for entry in entries:
        entry.month_id = row.id
    session.add_all(entries)
    record_audit(session, current_user=current_user, action="CLOSE", resource_type="doctor_share_month", resource_id=row.id,
                 new_value={"month": str(month), "total": str(total), "lines": sum(e.kind != NOTHING for e in entries)})
    await session.flush()
    return row
