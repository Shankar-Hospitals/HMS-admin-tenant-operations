"""A-31 (HMS-R053): health check-up packages.

Reception adds the package to the visit's bill like any service from the price list, and ``sell`` takes over: the lab tests
go on a lab order of the package, procedures on procedure orders, and the consultations wait. The bill decides the rest:

* paid: the lab may start, procedures can be done, and check-in with a doctor of the package charges nothing
  (``use_consultation``), on this visit or a later one until ``valid_until``;
* cancelled, refunded, or the package credited in full: it has ended. Tests the lab has not finished are then ordinary
  orders at their own price, which the desk bills or declines.

A consultation counts as used while its visit is not cancelled. Two check-ins at once cannot both use it: the patient's
packages are locked. Lock order: the visit, then the packages.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.department import Department
from app.models.tenant.doctor import Doctor
from app.models.tenant.invoice import CLOSED_INVOICE_STATUSES, CreditNoteLine, Invoice, InvoiceLine
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.package import PackagePart, PatientPackage, PatientPackagePart
from app.models.tenant.procedure_order import ProcedureOrder
from app.models.tenant.tariff import Service
from app.models.tenant.visit import Visit, VisitStatus
from app.services import tariff
from app.services.audit_service import record_audit
from app.services.invoice_lines import ZERO, d

VALID_DAYS = 30
PART_KINDS = ("lab", "procedure", "consultation")
SEEN = (VisitStatus.CONSULTATION_COMPLETED.value, VisitStatus.CLOSED.value)
LAB_DONE = ("verified", "completed")


# ── what a package consists of ────────────────────────────────────────────────

async def definition(session: AsyncSession, service: Service) -> dict:
    rows = (await session.execute(select(PackagePart, Service, Department.name)
                                  .outerjoin(Service, Service.id == PackagePart.service_id)
                                  .outerjoin(Department, Department.id == PackagePart.department_id)
                                  .where(PackagePart.package_id == service.id).order_by(PackagePart.position))).all()
    return {"valid_days": service.package_valid_days or VALID_DAYS, "doctor_amount": d(service.package_doctor_amount), "doctor_less": service.package_doctor_less, "parts": [
        {"service_id": part.service_id, "department_id": part.department_id, "qty": part.qty,
         "kind": item.category if item else "consultation", "name": item.name if item else f"Consultation, {department}"}
        for part, item, department in rows]}


async def define(session: AsyncSession, service: Service, valid_days: int, parts: list, doctor_amount: Decimal = ZERO,
                 doctor_less: Decimal | None = None) -> None:
    """Replace the parts. Packages already sold keep theirs."""
    if service.category != "package":
        raise HTTPException(status_code=422, detail="Only a package has parts")
    wanted = [p.service_id or p.department_id for p in parts]
    if len(set(wanted)) != len(wanted):
        raise HTTPException(status_code=422, detail="Each part can be on the list once")
    for part in parts:
        if part.service_id is None:
            if await session.get(Department, part.department_id) is None:
                raise HTTPException(status_code=422, detail="Department not found")
            continue
        item = await session.get(Service, part.service_id)
        if item is None or not item.is_active or item.category not in PART_KINDS:
            raise HTTPException(status_code=422, detail="Choose lab tests, procedures and consultations that are in use")
        if item.category == "lab" and (item.lab_test_id is None or part.qty != 1):
            raise HTTPException(status_code=422, detail=f"{item.name} must be a test of the lab's list, once per package")
        if item.category == "consultation" and item.doctor_id is None:
            raise HTTPException(status_code=422, detail=f"Choose a doctor or a department instead of {item.name}")
    await session.execute(delete(PackagePart).where(PackagePart.package_id == service.id))
    service.package_valid_days, service.package_doctor_amount, service.package_doctor_less = valid_days, doctor_amount, doctor_less
    session.add_all([PackagePart(package_id=service.id, position=n, service_id=p.service_id, department_id=p.department_id, qty=p.qty)
                     for n, p in enumerate(parts, start=1)])
    await session.flush()


# ── selling ──────────────────────────────────────────────────────────────────

async def sell(session: AsyncSession, visit: Visit, bill: Invoice, line: InvoiceLine, service: Service, current_user: dict) -> None:
    """``line`` charges a package on the visit's (locked) bill. A package without parts stays a plain charge."""
    parts = (await definition(session, service))["parts"]
    if not parts:
        return
    if d(line.qty) != 1:
        raise HTTPException(status_code=422, detail=f"{service.name} is for one patient. Add it once")
    earlier = list(await session.scalars(select(PatientPackage.id).where(
        PatientPackage.visit_id == visit.id, PatientPackage.service_id == service.id)))
    if any(state != "ended" for state in (await standing(session, earlier)).values()):
        raise HTTPException(status_code=409, detail=f"{service.name} is already on this visit's bill")
    actor, now = uuid.UUID(str(current_user["sub"])), datetime.now(timezone.utc)
    sold = PatientPackage(
        id=uuid.uuid4(), patient_id=visit.patient_id, visit_id=visit.id, service_id=service.id, invoice_line_id=line.id, name=service.name,
        valid_until=await tariff.tenant_today(session) + timedelta(days=service.package_valid_days or VALID_DAYS), sold_by=actor,
        doctor_amount=d(service.package_doctor_amount), doctor_less=service.package_doctor_less)
    session.add(sold)
    await session.flush()
    services = {s.id: s for s in await session.scalars(select(Service).where(Service.id.in_([p["service_id"] for p in parts if p["service_id"]])))}
    for part in parts:
        item = services.get(part["service_id"])
        if item is not None and not item.is_active:
            raise HTTPException(status_code=409, detail=f"{item.name} is switched off. Ask an administrator to change the parts of {service.name}")
    lab = await _order_tests(session, visit, sold, [services[p["service_id"]] for p in parts if p["kind"] == "lab"])
    position = 0
    for part in parts:
        for _ in range(part["qty"]):
            position += 1
            row = PatientPackagePart(
                id=uuid.uuid4(), patient_package_id=sold.id, position=position, kind=part["kind"], name=part["name"],
                service_id=part["service_id"], department_id=part["department_id"], lab_order_id=lab.id if part["kind"] == "lab" else None)
            if part["kind"] == "procedure":
                quote = await tariff.resolve_price(session, part["service_id"], rate_plan_id=visit.rate_plan_id,
                                                   facility_id=visit.facility_id, on=await tariff.tenant_today(session))
                order = ProcedureOrder(
                    id=uuid.uuid4(), visit_id=visit.id, patient_id=visit.patient_id, service_id=part["service_id"], service_name=part["name"],
                    qty=Decimal("1"), unit_price=quote.amount if quote else ZERO, rate_plan_id=quote.rate_plan_id if quote else None,
                    status="ORDERED", notes=f"Part of {service.name}", ordered_by=actor, ordered_at=now,
                    billing_status="BILLED", billed_by=actor, billed_at=now, invoice_line_id=line.id)
                session.add(order)
                await session.flush()
                row.procedure_order_id = order.id
            session.add(row)
    await session.flush()
    record_audit(session, current_user=current_user, action="CREATE", resource_type="patient_package", resource_id=sold.id,
                 patient_id=visit.patient_id, visit_id=visit.id,
                 new_value={"package": service.code, "valid_until": str(sold.valid_until), "parts": [p["name"] for p in parts]})


async def _order_tests(session: AsyncSession, visit: Visit, sold: PatientPackage, services: list[Service]) -> LabOrder | None:
    """One lab order for the package. A test the doctor had ordered and nobody billed moves onto it, so it is not paid twice."""
    from app.services.lab_order_service import snapshot_lab_test
    from app.services.lab_payment import NOT_STARTED, payments

    if not services:
        return None
    tests = [await snapshot_lab_test(session, s.lab_test_id, notes=f"Part of {sold.name}", rate_plan_id=visit.rate_plan_id,
                                     facility_id=visit.facility_id) for s in services]
    ours = {str(s.lab_test_id) for s in services}
    waiting = list(await session.scalars(select(LabOrder).where(LabOrder.visit_id == visit.id, LabOrder.status.in_(NOT_STARTED))
                                         .with_for_update()))
    billed = await payments(session, waiting)
    for order in waiting:
        rest = [t for t in order.tests or [] if str(t.get("test_id")) not in ours]
        if order.id in billed or len(rest) == len(order.tests or []):
            continue
        if rest:
            order.tests = rest
        elif order.patient_package_id:      # of an earlier package that has ended: its parts still name the order
            order.status, order.cancelled_at, order.cancelled_by = "cancelled", datetime.now(timezone.utc), sold.sold_by
            order.cancel_reason = f"Replaced by {sold.name}"
        else:
            await session.delete(order)
    order = LabOrder(id=uuid.uuid4(), visit_id=visit.id, facility_id=visit.facility_id, uhid=visit.uhid, tests=tests, status="ordered",
                     patient_package_id=sold.id)
    session.add(order)
    await session.flush()
    return order


# ── where a package stands ───────────────────────────────────────────────────

async def standing(session: AsyncSession, sold_ids: Iterable[uuid.UUID], sale=PatientPackage) -> dict[uuid.UUID, str]:
    """``paid``, ``unpaid`` or ``ended`` (the bill is cancelled or refunded, or the item credited in full).
    ``sale``: PatientPackage, or PatientCard for a health card.

    Payments count from the top of the bill, as for lab tests: a charge added later does not stop a paid package.
    """
    ids = list(sold_ids)
    if not ids:
        return {}
    after = select(func.coalesce(func.sum(InvoiceLine.total), 0)).where(
        InvoiceLine.invoice_id == Invoice.id, InvoiceLine.line_no > select(InvoiceLine.line_no).where(
            InvoiceLine.id == sale.invoice_line_id).correlate(sale).scalar_subquery()
    ).correlate(Invoice, sale).scalar_subquery()
    credited = select(func.coalesce(func.sum(CreditNoteLine.total), 0)).where(
        CreditNoteLine.invoice_line_id == sale.invoice_line_id).correlate(sale).scalar_subquery()
    line = select(InvoiceLine.id, InvoiceLine.invoice_id, InvoiceLine.total).subquery()
    rows = (await session.execute(select(sale.id, Invoice.status, Invoice.total, Invoice.paid_amount, line.c.total, after, credited)
                                  .join(line, line.c.id == sale.invoice_line_id)
                                  .join(Invoice, Invoice.id == line.c.invoice_id).where(sale.id.in_(ids)))).all()
    found = {}
    for sold_id, status, total, paid, price, later, returned in rows:
        if status in CLOSED_INVOICE_STATUSES or (d(price) > 0 and d(returned) >= d(price)):
            found[sold_id] = "ended"
        else:
            found[sold_id] = "paid" if d(paid) >= d(total) - d(later) else "unpaid"
    return found


async def _open_consultation(session: AsyncSession, package_ids: list[uuid.UUID], doctor: Doctor) -> PatientPackagePart | None:
    """A consultation with this doctor that no living visit has used; the doctor's own part before one for the department."""
    if not package_ids:
        return None
    service_id = await session.scalar(select(Service.id).where(Service.doctor_id == doctor.id))
    fits = [PatientPackagePart.service_id == service_id] if service_id else []
    if doctor.department_id:
        fits.append(PatientPackagePart.department_id == doctor.department_id)
    if not fits:
        return None
    return await session.scalar(
        select(PatientPackagePart).join(PatientPackage, PatientPackage.id == PatientPackagePart.patient_package_id)
        .outerjoin(Visit, Visit.id == PatientPackagePart.visit_id)
        .where(PatientPackagePart.patient_package_id.in_(package_ids), PatientPackagePart.kind == "consultation", or_(*fits),
               or_(PatientPackagePart.visit_id.is_(None), Visit.status == VisitStatus.CANCELLED.value))
        .order_by(PatientPackagePart.service_id.is_(None), PatientPackage.valid_until, PatientPackagePart.position).limit(1))


async def _usable(session: AsyncSession, patient_id: uuid.UUID, on: date, *, lock: bool, bought_on: uuid.UUID | None = None) -> dict[uuid.UUID, PatientPackage]:
    stmt = select(PatientPackage).where(PatientPackage.patient_id == patient_id, PatientPackage.valid_until >= on).order_by(PatientPackage.id)
    found = {p.id: p for p in await session.scalars(stmt.with_for_update() if lock else stmt)}
    states = await standing(session, found)
    return {i: p for i, p in found.items() if states[i] == "paid" or (states[i] == "unpaid" and bought_on is not None and p.visit_id == bought_on)}


async def covering(session: AsyncSession, patient_id: uuid.UUID, doctor: Doctor, on: date) -> str | None:
    """The package that would pay for a consultation with this doctor on that day."""
    usable = await _usable(session, patient_id, on, lock=False)
    part = await _open_consultation(session, list(usable), doctor)
    return usable[part.patient_package_id].name if part else None


async def use_consultation(session: AsyncSession, visit: Visit, doctor: Doctor, *, bought_now: bool = False) -> str | None:
    """The name of the paid package that covers this consultation, which is then used up by the visit. ``bought_now``: also
    an unpaid one on this visit's own bill, which is paid together with the fee."""
    usable = await _usable(session, visit.patient_id, await tariff.tenant_today(session), lock=True,
                           bought_on=visit.id if bought_now else None)
    part = await _open_consultation(session, list(usable), doctor)
    if part is None:
        return None
    part.visit_id = visit.id
    await session.flush()
    return usable[part.patient_package_id].name


async def release_consultation(session: AsyncSession, visit: Visit) -> None:
    """The visit goes to another doctor: its package consultation can be used again."""
    for part in await session.scalars(select(PatientPackagePart).where(PatientPackagePart.visit_id == visit.id)):
        part.visit_id = None
    await session.flush()


# ── for the desk ─────────────────────────────────────────────────────────────

def _state(part: PatientPackagePart, orders: dict, procedures: dict, visits: dict) -> str:
    if part.kind == "lab":
        status = orders[part.lab_order_id].status
        return "done" if status in LAB_DONE else "cancelled" if status == "cancelled" else "open" if status == "ordered" else "started"
    if part.kind == "procedure":
        return {"DONE": "done", "CANCELLED": "cancelled"}.get(procedures[part.procedure_order_id].status, "open")
    visit = visits.get(part.visit_id)
    if visit is None or visit.status == VisitStatus.CANCELLED.value:
        return "open"
    return "done" if visit.status in SEEN else "started"


async def of_patient(session: AsyncSession, patient_id: uuid.UUID) -> list[dict]:
    """The patient's packages, newest first, with what is done and what is open."""
    from app.services import worklist

    sold = list(await session.scalars(select(PatientPackage).where(PatientPackage.patient_id == patient_id)
                                      .order_by(PatientPackage.created_at.desc()).limit(20)))
    if not sold:
        return []
    states, today = await standing(session, [p.id for p in sold]), await tariff.tenant_today(session)
    parts = list(await session.scalars(select(PatientPackagePart).where(PatientPackagePart.patient_package_id.in_([p.id for p in sold]))
                                       .order_by(PatientPackagePart.position)))
    orders = await worklist.load(session, LabOrder, (p.lab_order_id for p in parts))
    procedures = await worklist.load(session, ProcedureOrder, (p.procedure_order_id for p in parts))
    visits = await worklist.load(session, Visit, (p.visit_id for p in parts))
    return [{"id": p.id, "name": p.name, "sold_at": p.created_at, "visit_id": p.visit_id, "valid_until": p.valid_until,
             "state": states[p.id], "expired": p.valid_until < today,
             "parts": [{"kind": part.kind, "name": part.name, "state": _state(part, orders, procedures, visits)}
                       for part in parts if part.patient_package_id == p.id]} for p in sold]


async def extend(session: AsyncSession, package_id: uuid.UUID, valid_until: date, reason: str, current_user: dict) -> PatientPackage:
    sold = await session.scalar(select(PatientPackage).where(PatientPackage.id == package_id).with_for_update())
    if sold is None:
        raise HTTPException(status_code=404, detail="Package not found")
    if (await standing(session, [sold.id]))[sold.id] == "ended":
        raise HTTPException(status_code=409, detail="This package was cancelled or refunded")
    if valid_until < await tariff.tenant_today(session):
        raise HTTPException(status_code=422, detail="Choose today or a later day")
    old, sold.valid_until = sold.valid_until, valid_until
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="patient_package", resource_id=sold.id,
                 patient_id=sold.patient_id, visit_id=sold.visit_id, old_value={"valid_until": str(old)},
                 new_value={"valid_until": str(valid_until)}, reason=reason)
    await session.flush()
    return sold
