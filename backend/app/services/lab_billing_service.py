"""Lab billing: puts a lab order on the visit's lab bill, at the billing desk (HMS-R070) or else at verification."""

import uuid
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.models.tenant.invoice import LAB_BILL_SOURCE, Invoice, InvoiceLine
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.package import PatientPackage
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit
from app.models.tenant.tariff import Service
from app.services.audit_service import record_audit
from app.services import health_cards
from app.services.invoice_lines import LineInput, add_lines, d, open_visit_bill, q
from app.services.packages import standing
from app.services.tariff import DEFAULT_SAC


class LabPricingError(Exception):
    """Raised when a test snapshot has no server-derived price at all —
    distinct from an intentionally configured zero price, which is valid."""


async def create_lab_invoice_if_needed(
    session: AsyncSession,
    lab_order_id: uuid.UUID,
    visit_id: uuid.UUID,
    tests: list,
    patient_id: uuid.UUID | None,
    current_user: dict,
) -> Invoice | None:
    """A-14, HMS-R070: add a lab order's tests to the visit's lab bill, once. Lab charges are never on the visit's
    own bill (decision 1 Jan 2027), except those billed there before.

    Returns the bill the lines are on. Idempotent: the visit row is locked while the bill is found or
    created, and an order whose lines are already on a live invoice of the visit (including a legacy per-order
    lab invoice) is not billed again. Prices are the ones snapshotted at order time (A-13 tariff); the GST rate
    and SAC come from the test's tariff service.
    """
    order = await session.get(LabOrder, lab_order_id)
    if order is not None and order.patient_package_id:      # A-31: part of a package, paid on the package's bill
        sold = await session.get(PatientPackage, order.patient_package_id)
        if (await standing(session, [sold.id]))[sold.id] != "ended":
            return await session.scalar(select(Invoice).join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
                                        .where(InvoiceLine.id == sold.invoice_line_id))

    legacy = await session.scalar(select(Invoice).where(
        Invoice.lab_order_id == lab_order_id, Invoice.status.not_in(("cancelled", "refunded"))))
    if legacy is not None:
        return legacy

    visit = await session.get(Visit, visit_id)
    patient = await session.get(Patient, patient_id) if patient_id else None
    uhid = patient.uhid if patient else visit.uhid if visit else None
    if visit is None or not uhid:
        raise ValueError("Lab invoice requires a Visit or Patient with a UHID")

    # A test dict with no "price" key at all means it was never snapshotted from the Lab Test Master (e.g. a
    # legacy free-text order): a data-contract error that must not silently become a zero charge. An explicit
    # price of 0.0 (a genuinely free test) is valid and billed as such.
    for test in tests:
        if "price" not in test:
            raise LabPricingError(
                f"Lab test '{test.get('test_name') or test.get('test') or test.get('test_code') or 'unknown'}' "
                "has no server-snapshotted price and cannot be billed."
            )

    await open_visit_bill(session, visit, create=False)     # locks the visit row
    billed = await session.scalar(select(Invoice).join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id).where(
        Invoice.visit_id == visit_id, Invoice.status.not_in(("cancelled", "refunded")), InvoiceLine.source == "lab",
        InvoiceLine.source_ref.like(f"{lab_order_id}:%")).limit(1))
    if billed is not None:      # perhaps on the visit's bill, from before lab charges had their own
        return billed
    bill = await open_visit_bill(session, visit, uhid=uhid, source=LAB_BILL_SOURCE)

    percent, words = await health_cards.lab_discount(session, patient_id or visit.patient_id)      # HMS-R053
    lines: list[LineInput] = []
    for n, test in enumerate(tests, start=1):
        test_name = test.get("test_name") or test.get("test", "Lab Test")
        test_code = test.get("test_code", "")
        service = None
        if test.get("test_id"):
            try:
                service = await session.scalar(select(Service).where(Service.lab_test_id == uuid.UUID(str(test["test_id"]))))
            except ValueError:
                service = None
        lines.append(LineInput(
            description=(f"{test_code}: {test_name}" if test_code else f"Lab Test: {test_name}") + words,
            rate=d(test["price"]),
            discount=q(d(test["price"]) * percent / 100),
            gst_rate=d(service.gst_rate) if service else d(0),
            hsn_sac=service.sac_hsn if service else DEFAULT_SAC,
            service_id=service.id if service else None,
            source="lab",
            source_ref=f"{lab_order_id}:{n}",
            details={"lab_order_id": str(lab_order_id), "test_id": str(test.get("test_id")) if test.get("test_id") else None,
                     "test_code": test_code},
        ))
    added = await add_lines(session, bill, lines) if lines else []
    record_audit(
        session,
        current_user=current_user,
        action="UPDATE",
        resource_type="invoice",
        resource_id=bill.id,
        patient_id=patient_id,
        visit_id=visit_id,
        new_value={
            "lab_order_id": str(lab_order_id),
            "lines_added": len(added),
            "lab_amount": str(sum((line.total for line in added), d(0))),
            "total": str(bill.total),
            "status": bill.status,
            "source": bill.source,
        },
    )
    await session.flush()
    return bill
