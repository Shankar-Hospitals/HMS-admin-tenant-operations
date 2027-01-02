"""
Billing API — invoice creation, line-item management, and payment processing.
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Annotated, List, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.responses import Response
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.api.dependencies import get_facility_id
from app.core.dependencies import ensure_feature_enabled, require_permission, require_role, require_feature, roles_with_permission
from app.core.invoice_pdf_service import (
    build_invoice_pdf,
    canonical_invoice_snapshot,
)
from app.core.razorpay_service import create_razorpay_order, fetch_order_payments, verify_webhook_signature
from app.services.razorpay_keys import HOSPITAL, account_for, tenant_razorpay_keys
from app.db.engine import AsyncSessionLocal, get_session
from app.models.tenant.document import DOCUMENT_TYPE_INVOICE
from app.models.tenant.invoice import (
    BillingApprovalRequest,
    CreditNote,
    CreditNoteLine,
    DiscountLimit,
    CLOSED_INVOICE_STATUSES,
    LAB_BILL_SOURCE,
    VISIT_BILL_SOURCE,
    Invoice,
    Payment,
    Refund,
)
from app.models.tenant.tariff import Service
from app.models.public.user import Tenant
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.pharmacy_dispense import PharmacyDispense
from app.models.tenant.queue_token import QueueToken
from app.models.tenant.visit import Visit
from app.schemas.document import DocumentVersionRead
from app.schemas.invoice import (
    BillingDues,
    BillingWorkItem,
    ApprovalDecision,
    ApprovalRequestItem,
    ApprovalRequestRead,
    CreditNoteCreate,
    CreditNoteRead,
    DiscountLimitRead,
    DiscountLimitWrite,
    DiscountRequestCreate,
    InvoiceCreate,
    InvoiceLineRead,
    InvoicePayment,
    InvoiceRead,
    QueueBillRead,
    PaymentRead,
    RefundByHand,
    RefundPartRead,
    RefundCreate,
    VisitStatement,
)
from app.services import billing_controls, billing_worklist, covers, health_cards, lab_payment, packages, payment_refunds, tariff, worklist
from app.services.invoice_lines import (
    LineInput,
    add_lines,
    allocate_discount,
    q,
    compute_line,
    invoice_lines,
    open_visit_bill,
    visit_statement,
)
from app.services.cash_shifts import ShiftError, require_open_shift
from app.services.invoice_payments import PaymentRejected, apply_payment
from app.services.outbox import emit_invoice_paid
from app.services.document_service import (
    DocumentFinalizationError,
    DocumentIntegrityError,
    finalize_document,
    get_version as get_document_version,
    list_versions as list_document_versions,
    read_document_bytes,
)
from app.services.document_storage import LocalFileDocumentStorage
from app.services.audit_service import record_audit
from app.services.patient_routing import follow_bill
from app.services.pharmacy_dispensing import authorize_pharmacy_billing, confirm_dispense_stock_consumption, release_dispense_reservations
from app.websocket.manager import ws_manager

logger = logging.getLogger(__name__)

_invoice_document_storage = LocalFileDocumentStorage()


def _extract_razorpay_context(event_data: dict) -> dict:
    """Return the normalized Razorpay order/payment metadata for webhook handling."""
    payment_entity = event_data.get("payload", {}).get("payment", {}).get("entity", {})
    order_entity = event_data.get("payload", {}).get("order", {}).get("entity", {})
    order_notes = order_entity.get("notes") or {}
    payment_notes = payment_entity.get("notes") or {}
    order_tenant = order_notes.get("tenant_schema")
    payment_tenant = payment_notes.get("tenant_schema")
    tenant_schema = (order_tenant or payment_tenant or "")

    return {
        "order_id": payment_entity.get("order_id") or order_entity.get("id"),
        "payment_id": payment_entity.get("id"),
        "payment_method": payment_entity.get("method"),
        "tenant_schema": tenant_schema,
        "order_notes": order_notes,
        "payment_notes": payment_notes,
        "tenant_conflict": bool(order_tenant and payment_tenant and order_tenant != payment_tenant),
    }


# Protected router — requires billing feature enabled in tenant's plan
router = APIRouter(dependencies=[Depends(require_feature("billing"))])

# Public router — Razorpay webhook must be reachable without JWT
# (Razorpay's servers call this directly; auth is via HMAC signature)
webhook_router = APIRouter()


async def _require_pharmacy_permission(session: AsyncSession, current_user: dict, permission: str) -> None:
    if not user_roles.acts_as(current_user, *await roles_with_permission(session, current_user, permission)):
        raise HTTPException(status_code=403, detail="Insufficient permissions")


@router.get("/public-config")
async def public_billing_config(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("pharmacist", "receptionist", "billing_officer", "nurse", "hospital_admin")),
):
    """Returns the hospital's public Razorpay key ID so the frontend can open checkout ("" when not set up)."""
    keys = await tenant_razorpay_keys(session, current_user.get("tenant_schema"))
    return {"razorpay_key_id": keys.key_id if keys else ""}


_PAYMENTS_NOT_CONFIGURED = "Payments not configured: this hospital has no active Razorpay connection."


@router.get("/config")
async def billing_config(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("pharmacist", "receptionist", "billing_officer", "nurse", "hospital_admin")),
):
    """Same as ``/public-config``, at the path older clients used (A-39). Staff only; it was unauthenticated."""
    return await public_billing_config(session=session, current_user=current_user)


@router.get("", response_model=List[InvoiceRead])
async def list_invoices(
    visit_id: uuid.UUID | None = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    date_from: worklist.DateFrom = None,
    date_to: worklist.DateTo = None,
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    """One page of bills, newest first (HMS-R004): today's and unpaid older ones; all of them for a visit or dates."""
    start = await worklist.today_start(session)
    stmt = select(Invoice).where(*await worklist.scope(
        session, Invoice.created_at, start=start, date_from=date_from, date_to=date_to, everything=visit_id is not None,
        still_open=Invoice.status.in_(("draft", "pending", "partially_paid"))))
    if visit_id:
        stmt = stmt.where(Invoice.visit_id == visit_id)
    if status_filter:
        stmt = stmt.where(Invoice.status == status_filter)
    return await worklist.fetch(session, stmt, order_by=(Invoice.created_at.desc(),), key=Invoice.id,
                                page=page, page_size=page_size, response=response)


@router.get("/worklist", response_model=List[BillingWorkItem])
async def billing_worklist_page(
    state: Literal["unpaid", "part_paid", "paid", "to_refund"] = "unpaid",
    older: Annotated[bool, Query(description="Unpaid or part-paid bills from before today instead of today's")] = False,
    q: Annotated[str | None, Query(max_length=100, description="Name, phone, UHID, today's token or receipt number; any date and state")] = None,
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """HMS-R009: the billing home. A search also finds today's patients who have no bill yet."""
    return await billing_worklist.bills(session, facility_id, state=state, older=older, q=(q or "").strip(), page=page,
                                        page_size=page_size, response=response)


@router.get("/dues", response_model=BillingDues)
async def billing_dues(
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
    facility_id: uuid.UUID = Depends(get_facility_id),
):
    """HMS-R009: what is still to collect, from today's bills and from older ones."""
    start = await worklist.today_start(session)
    today, today_count = await billing_worklist.dues(session, facility_id, start=start)
    older, older_count = await billing_worklist.dues(session, facility_id, end=start)
    return BillingDues(today_total=today, today_count=today_count, older_total=older, older_count=older_count)


def _invoice_to_snapshot(invoice: Invoice, visit: Visit | None, patient: Patient | None,
                         lines: list | None = None) -> dict:
    return canonical_invoice_snapshot(
        {
            "lines": lines or [],
            "id": invoice.id,
            "visit_id": invoice.visit_id,
            "uhid": invoice.uhid,
            "line_items": invoice.line_items,
            "subtotal": invoice.subtotal,
            "discount": invoice.discount,
            "tax": invoice.tax,
            "total": invoice.total,
            "paid_amount": invoice.paid_amount,
            "status": invoice.status,
            "payment_method": invoice.payment_method,
            "receipt_number": invoice.receipt_number,
            "source": invoice.source,
            "pharmacy_queue_id": invoice.pharmacy_queue_id,
            "pharmacy_dispense_id": invoice.pharmacy_dispense_id,
            "created_at": invoice.created_at,
            "paid_at": invoice.paid_at,
            "patient_id": patient.id if patient else None,
            "patient_name": f"{patient.first_name} {patient.last_name}".strip() if patient else None,
            "patient_phone": patient.phone if patient else None,
            "doctor_id": visit.doctor_id if visit else None,
            "department_id": visit.department_id if visit else None,
        }
    )


BILL_CHANGED = "Money was taken or returned on this bill since you opened it. Check the bill before you try again"


async def _record_payment(
    invoice: Invoice,
    payload: InvoicePayment,
    session: AsyncSession,
    current_user: dict | None = None,
) -> Payment:
    if invoice.source == "pharmacy_dispense":
        record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_INITIATED", resource_type="invoice", resource_id=invoice.id, visit_id=invoice.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(invoice.pharmacy_dispense_id), "payment_method": payload.payment_method, "amount": str(payload.amount if payload.amount is not None else invoice.balance)})
    if payload.expected_paid is not None and payload.expected_paid != Decimal(str(invoice.paid_amount or 0)):
        raise HTTPException(status_code=409, detail=BILL_CHANGED)
    visit = await session.get(Visit, invoice.visit_id)
    try:
        shift = await require_open_shift(session, current_user)  # A-16: counter money belongs to a cash shift
        payment = await apply_payment(
            session, invoice,
            amount=payload.amount if payload.amount is not None else invoice.balance,
            payment_method=payload.payment_method,
            transaction_reference=payload.transaction_reference,
            gateway="razorpay" if payload.payment_method == "razorpay" else None,
            shift=shift,
        )
    except ShiftError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except PaymentRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payment is None:
        raise HTTPException(status_code=409, detail="This transaction reference was already recorded")
    if invoice.status == "paid":
        if visit is not None and invoice.source == VISIT_BILL_SOURCE:
            visit.billing_completed_at = payment.paid_at
        if invoice.source == "pharmacy_dispense":
            record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_COMPLETED", resource_type="invoice", resource_id=invoice.id, visit_id=invoice.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(invoice.pharmacy_dispense_id), "paid_amount": str(invoice.paid_amount), "payment_method": payload.payment_method})
    record_audit(
        session,
        current_user=current_user,
        action="CREATE",
        resource_type="payment",
        resource_id=payment.id,
        patient_id=visit.patient_id if visit else None,
        visit_id=invoice.visit_id,
        new_value={
            "invoice_id": invoice.id,
            "amount": str(payment.amount),
            "payment_method": payload.payment_method,
            "status": invoice.status,
        },
    )
    return payment


async def _authorize_linked_pharmacy_dispense(
    invoice: Invoice,
    session: AsyncSession,
    *,
    confirmed_by: uuid.UUID | None = None,
    current_user: dict | None = None,
) -> None:
    """Authorize a linked pharmacy dispense after the invoice is fully paid."""
    if invoice.status != "paid" or not invoice.pharmacy_dispense_id:
        return
    dispense = await session.get(PharmacyDispense, invoice.pharmacy_dispense_id)
    if dispense is None:
        raise HTTPException(status_code=409, detail="Pharmacy dispense linked to invoice was not found")
    if dispense.status == "CONFIRMED" and dispense.billing_status == "AUTHORIZED":
        return
    try:
        # The payment authorizes the dispense; without this the confirmation below refuses it (HMS-R006).
        await authorize_pharmacy_billing(
            session,
            dispense_id=dispense.id,
            tenant_id=dispense.tenant_id,
            facility_id=dispense.facility_id,
            confirmed_by=confirmed_by,
            invoice_id=invoice.id,
        )
        await confirm_dispense_stock_consumption(
            session,
            dispense_id=dispense.id,
            tenant_id=dispense.tenant_id,
            facility_id=dispense.facility_id,
            confirmed_by=confirmed_by,
            billing_authorized=True,
        )
        record_audit(
            session,
            current_user=current_user,
            action="PHARMACY_DISPENSE_AUTHORIZED",
            resource_type="pharmacy_dispense",
            resource_id=dispense.id,
            patient_id=dispense.patient_id,
            visit_id=dispense.visit_id,
            new_value={"invoice_id": str(invoice.id), "status": dispense.status, "billing_status": dispense.billing_status},
        )
        if dispense.status == "CONFIRMED":
            record_audit(
                session,
                current_user=current_user,
                action="PHARMACY_DISPENSE_CONFIRMED",
                resource_type="pharmacy_dispense",
                resource_id=dispense.id,
                patient_id=dispense.patient_id,
                visit_id=dispense.visit_id,
                new_value={"invoice_id": str(invoice.id), "status": dispense.status},
            )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("", response_model=InvoiceRead, status_code=status.HTTP_201_CREATED)
async def create_invoice(
    payload: InvoiceCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    """Add charges to the visit's consolidated bill (A-14), opening the bill if the visit has none.

    Each line may name a tariff ``service_id`` (its SAC and GST rate are used) or give a free-text description
    and amount (GST from ``gst_rate``, default 0), which needs the right to type charges (HMS-R043). A service without
    an amount is charged at today's price for the visit's rate plan and facility. A bill-level ``discount`` is spread
    over the new lines before GST. Where the lab has its own payment account (HMS-R044) lab services go on the visit's lab
    bill; sent together with other charges, ``lab_bill_id`` names it. GST is always computed from the lines: a non-zero ``tax`` is refused.
    """
    visit = await session.get(Visit, payload.visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    if payload.tax:
        raise HTTPException(status_code=422, detail="Tax is computed from each line's GST rate; send gst_rate on the lines instead")
    if not payload.line_items:
        raise HTTPException(status_code=422, detail="At least one line is required")

    patient = await session.get(Patient, visit.patient_id)
    today, may_type = await tariff.tenant_today(session), await tariff.may_type_charges(session, current_user)
    inputs: list[LineInput] = []
    overridden: list[dict] = []
    for item in payload.line_items:
        service = await session.get(Service, item.service_id) if item.service_id else None
        if item.service_id and (service is None or not service.is_active):
            raise HTTPException(status_code=422, detail="Service not found or inactive")
        if service is not None and service.lab_test_id and await lab_payment.ordered_test(session, visit.id, service.lab_test_id):
            raise HTTPException(status_code=409, detail=f"The doctor ordered {service.name}. Bill it from Lab tests to bill, so that the lab can start")
        given = item.rate if item.rate is not None else item.amount or None
        if service is None and not may_type:
            raise HTTPException(status_code=403, detail="Choose the charge from the price list. Your role cannot type one")
        rate = given
        if service is not None:         # HMS-R043: the price list decides, not the cashier
            quote = await tariff.resolve_price(session, service.id, rate_plan_id=visit.rate_plan_id,
                                               facility_id=visit.facility_id, on=today)
            if quote is None and (given is None or not may_type):
                raise HTTPException(status_code=422, detail=f"{service.name} has no price today. Add it to the price list")
            if quote is not None and given is not None and tariff.money(given) != quote.amount and not may_type:
                raise HTTPException(status_code=403, detail=f"The price of {service.name} is {quote.amount}. Your role cannot charge another")
            rate = quote.amount if given is None else given
            if quote is not None and tariff.money(rate) != quote.amount:
                overridden.append({"service": service.code, "list_price": str(quote.amount), "charged": str(tariff.money(rate))})
        source = service.category if service and service.category in ("consultation", "lab", "procedure", "package", "card") else "other"
        inputs.append(LineInput(
            description=(item.description if may_type else None) or (service.name if service else "Charge"),
            qty=Decimal(str(item.qty)),
            rate=Decimal(str(rate or 0)),
            gst_rate=Decimal(str(service.gst_rate)) if service else Decimal(str(item.gst_rate or 0)),
            hsn_sac=(service.sac_hsn if service else item.hsn_sac),
            service_id=service.id if service else None,
            source=source,
        ))
        if source == "lab" and quote is not None and tariff.money(rate) == quote.amount:     # HMS-R053: the health card
            percent, words = await health_cards.lab_discount(session, visit.patient_id)
            line = inputs[-1]
            line.discount, line.description = q(line.qty * q(line.rate) * percent / 100), line.description + words
    try:
        allocate_discount(inputs, Decimal(str(payload.discount or 0)))
        groups = [(name, lines) for name, lines in (    # HMS-R070: lab charges are on a bill of their own
            (VISIT_BILL_SOURCE, [li for li in inputs if li.source != "lab"]),
            (LAB_BILL_SOURCE, [li for li in inputs if li.source == "lab"])) if lines]
        changed = []
        for bill_source, lines in groups:
            bill = await open_visit_bill(session, visit, uhid=patient.uhid if patient else None, source=bill_source)
            gross_added = sum((compute_line(li).taxable_value + compute_line(li).discount for li in lines), Decimal("0"))
            discount = sum((Decimal(str(li.discount)) for li in lines), Decimal("0"))
            await _controls(billing_controls.check_inline_discount(     # what a health card gives needs no approval by itself
                session, bill, current_user, discount if payload.discount else Decimal("0"), gross_added))
            created = not bill.line_items
            added = await add_lines(session, bill, lines)
            changed.append((bill, created, discount, added))
            for line in added:
                if line.source in ("package", "card"):      # HMS-R053: what it gives is ordered, followed and applied
                    sell = packages.sell if line.source == "package" else health_cards.sell
                    await sell(session, visit, bill, line, await session.get(Service, line.service_id), current_user)
                    await covers.lower_todays_fee(session, visit, bill)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if visit.billing_started_at is None:
        visit.billing_started_at = datetime.now(timezone.utc)
    for bill, created, discount, added in changed:
        record_audit(
            session,
            current_user=current_user,
            action="CREATE" if created else "UPDATE",
            resource_type="invoice",
            resource_id=bill.id,
            visit_id=bill.visit_id,
            new_value={
                "lines_added": [{"description": li.description, "total": str(li.total), "gst_rate": str(li.gst_rate)}
                                for li in added],
                **({"other_than_list_price": overridden} if overridden else {}),
                "discount": str(discount),
                "total": str(bill.total),
                "status": bill.status,
            },
        )

    # Billing is a separate downstream workflow; it does not mutate OPD visit state.

    await session.commit()
    bill = changed[0][0]
    await session.refresh(bill)
    result = InvoiceRead.model_validate(bill)
    if len(changed) > 1:
        result.lab_bill_id = changed[1][0].id
    return result


@router.get("/visit/{visit_id}/statement", response_model=VisitStatement)
async def get_visit_statement(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "doctor", "hospital_admin")),
):
    """Every charge of the visit: the consolidated bill and any pharmacy invoices, with GST totals by rate."""
    if not await session.get(Visit, visit_id):
        raise HTTPException(status_code=404, detail="Visit not found")
    return await visit_statement(session, visit_id)


@router.get("/{invoice_id}/lines", response_model=List[InvoiceLineRead])
async def list_invoice_lines(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "doctor", "hospital_admin")),
):
    if not await session.get(Invoice, invoice_id):
        raise HTTPException(status_code=404, detail="Invoice not found")
    return await invoice_lines(session, invoice_id)


# A-14: the visit's live consolidated bill when there is one, else its latest invoice.
_VISIT_BILL_FIRST = ((Invoice.source == VISIT_BILL_SOURCE).desc(), Invoice.status.in_(CLOSED_INVOICE_STATUSES).asc(),
                     Invoice.created_at.desc())


@router.get("/queue-bills", response_model=List[QueueBillRead])
async def list_queue_bills(
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "doctor", "hospital_admin")),
):
    """The bill of every visit with a queue token from the last 24 hours, in one call. The bill chosen is the one
    ``GET /billing/visit/{visit_id}`` returns."""
    recent = select(QueueToken.visit_id).where(QueueToken.issued_at >= datetime.now(timezone.utc) - timedelta(hours=24))
    return (await session.execute(
        select(Invoice.visit_id, Invoice.id, Invoice.status, Invoice.total, Invoice.razorpay_order_id)
        .where(Invoice.visit_id.in_(recent))
        .distinct(Invoice.visit_id)
        .order_by(Invoice.visit_id, *_VISIT_BILL_FIRST)
    )).all()


@router.get("/visit/{visit_id}", response_model=InvoiceRead)
async def get_invoice_by_visit(
    visit_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "doctor", "hospital_admin")),
):
    invoice = (await session.execute(
        select(Invoice)
        .where(Invoice.visit_id == visit_id)
        .order_by(*_VISIT_BILL_FIRST)
        .limit(1)
    )).scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found for this visit")
    return invoice


@router.post("/{invoice_id}/pay", response_model=InvoiceRead)
async def pay_invoice(
    invoice_id: uuid.UUID,
    payload: InvoicePayment,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())  # A-50: one payment at a time
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.source == "pharmacy_dispense":
        await _require_pharmacy_permission(session, current_user, "PHARMACY_BILLING_PAYMENT")
    await _record_payment(invoice, payload, session, current_user)
    await _authorize_linked_pharmacy_dispense(
        invoice,
        session,
        confirmed_by=uuid.UUID(str(current_user["sub"])),
        current_user=current_user,
    )

    await session.commit()
    await session.refresh(invoice)

    # Notify → feedback trigger (Phase 4)
    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "invoice_paid",
        "invoice_id": str(invoice.id),
        "visit_id": str(invoice.visit_id),
    })

    return invoice


@router.post("/{invoice_id}/payments", response_model=PaymentRead, status_code=status.HTTP_201_CREATED)
async def record_invoice_payment(
    invoice_id: uuid.UUID,
    payload: InvoicePayment,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())  # A-50: one payment at a time
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.source == "pharmacy_dispense":
        await _require_pharmacy_permission(session, _, "PHARMACY_BILLING_PAYMENT")
    payment = await _record_payment(invoice, payload, session, _)
    await _authorize_linked_pharmacy_dispense(invoice, session, current_user=_)
    await session.commit()
    await session.refresh(payment)
    return payment


@router.get("/{invoice_id}/payments", response_model=List[PaymentRead])
async def list_invoice_payments(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    if not await session.get(Invoice, invoice_id):
        raise HTTPException(status_code=404, detail="Invoice not found")
    return (await session.execute(
        select(Payment).where(Payment.invoice_id == invoice_id).order_by(Payment.paid_at)
    )).scalars().all()


@router.get("/{invoice_id}/receipt", response_model=InvoiceRead)
async def get_invoice_receipt(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "hospital_admin")),
):
    invoice = await session.get(Invoice, invoice_id)
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.status not in ("paid", "refunded"):
        raise HTTPException(status_code=400, detail="Receipt is available after full payment")
    return invoice


@router.post("/{invoice_id}/documents/finalize", response_model=DocumentVersionRead, status_code=status.HTTP_201_CREATED)
async def finalize_invoice_document(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "billing_officer", "hospital_admin")),
):
    invoice = await session.get(Invoice, invoice_id)
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.status not in ("paid", "refunded"):
        raise HTTPException(status_code=400, detail="Invoice document can be finalized only after payment")

    visit = await session.get(Visit, invoice.visit_id)
    patient = await session.get(Patient, visit.patient_id) if visit else None
    snapshot = _invoice_to_snapshot(invoice, visit, patient, await invoice_lines(session, invoice.id))

    generated_by_user_id = None
    sub = current_user.get("sub")
    if sub:
        try:
            generated_by_user_id = uuid.UUID(str(sub))
        except ValueError:
            generated_by_user_id = None

    try:
        document = await finalize_document(
            session,
            document_type=DOCUMENT_TYPE_INVOICE,
            parent_id=invoice.id,
            snapshot=snapshot,
            render_pdf=build_invoice_pdf,
            storage=_invoice_document_storage,
            generated_by_user_id=generated_by_user_id,
        )
    except DocumentFinalizationError as exc:
        raise HTTPException(status_code=409, detail="Could not finalize invoice document, please retry") from exc

    record_audit(
        session,
        current_user=current_user,
        action="CREATE",
        resource_type="invoice_document",
        resource_id=document.id,
        patient_id=visit.patient_id if visit else None,
        visit_id=invoice.visit_id,
        new_value={
            "invoice_id": str(invoice.id),
            "version": document.version,
            "checksum_sha256": document.checksum_sha256,
            "storage_key": document.storage_key,
        },
    )
    await session.commit()
    await session.refresh(document)
    return document


@router.get("/{invoice_id}/documents", response_model=List[DocumentVersionRead])
async def list_invoice_documents(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "doctor", "hospital_admin")),
):
    if not await session.get(Invoice, invoice_id):
        raise HTTPException(status_code=404, detail="Invoice not found")
    return await list_document_versions(session, DOCUMENT_TYPE_INVOICE, invoice_id)


@router.get("/{invoice_id}/documents/{version}/download")
async def download_invoice_document(
    invoice_id: uuid.UUID,
    version: int,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "doctor", "hospital_admin")),
):
    if not await session.get(Invoice, invoice_id):
        raise HTTPException(status_code=404, detail="Invoice not found")
    document = await get_document_version(session, DOCUMENT_TYPE_INVOICE, invoice_id, version)
    if not document:
        raise HTTPException(status_code=404, detail="Invoice document version not found")

    try:
        pdf_bytes = read_document_bytes(_invoice_document_storage, document)
    except DocumentIntegrityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="invoice-{invoice_id}-v{version}.pdf"'},
    )


@router.post("/{invoice_id}/refund", response_model=InvoiceRead)
async def refund_invoice(
    invoice_id: uuid.UUID,
    payload: RefundCreate,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    """Refund everything still refundable on a paid bill, through a credit note (A-15)."""
    invoice = await _locked_invoice(session, invoice_id)
    if invoice.source == "pharmacy_dispense":
        await _require_pharmacy_permission(session, _, "PHARMACY_BILLING_PAYMENT")
    _unchanged(invoice, payload.expected_refunded)
    if invoice.status not in ("paid", "partially_paid"):
        raise HTTPException(status_code=400, detail="Only paid invoices can be refunded")
    refundable = Decimal(str(invoice.paid_amount)) - Decimal(str(invoice.refunded_amount or 0))
    if payload.amount is not None and Decimal(str(payload.amount)) != refundable:
        raise HTTPException(status_code=400, detail="Only full invoice refunds are supported here; use a credit note for part of a bill")
    old_status = invoice.status
    channel, shift = await _refund_channel(session, invoice, _, payload.refund_method)
    note = await _controls(billing_controls.issue_credit_note(session, invoice, _, reason=payload.reason,
                                                              payment_method=channel.payment_method, shift=shift))
    record_audit(
        session,
        current_user=_,
        action="REFUND",
        resource_type="invoice",
        resource_id=invoice.id,
        visit_id=invoice.visit_id,
        old_value={"status": old_status, "paid_amount": str(invoice.paid_amount)},
        new_value={"status": invoice.status, "refund_amount": str(refundable), "credit_note_total": str(note.total), "credit_note": note.credit_note_number},
        reason=payload.reason,
    )
    await session.commit()
    await session.refresh(invoice)
    return invoice


@router.post("/{invoice_id}/cancel", response_model=InvoiceRead)
async def cancel_invoice(
    invoice_id: uuid.UUID,
    payload: RefundCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    """Cancel an unpaid invoice (reason required) and release any linked Pharmacy reservation.

    A-15: a hospital admin cancels at once and is recorded as the approver. Anyone else files a cancellation
    request (202, ``{"approval_request": ...}``) that a hospital admin approves. Pharmacy dispense invoices keep
    their own permission (``PHARMACY_BILLING_CANCEL``) and are cancelled at once.
    """
    invoice = await _locked_invoice(session, invoice_id)
    if invoice.source == "pharmacy_dispense":
        await _require_pharmacy_permission(session, current_user, "PHARMACY_BILLING_CANCEL")
    if invoice.status in ("paid", "refunded"):
        raise HTTPException(status_code=409, detail="Paid invoices must use the refund workflow")
    if invoice.status == "cancelled":
        return invoice
    if not (payload.reason or "").strip():
        raise HTTPException(status_code=422, detail="A cancellation reason is required")
    old_status = invoice.status
    if invoice.source != "pharmacy_dispense" and not user_roles.acts_as(current_user, *billing_controls.CANCEL_APPROVER_ROLES):
        req = await _controls(billing_controls.request_cancellation(session, invoice, current_user, payload.reason.strip()))
        record_audit(session, current_user=current_user, action="REQUEST_CANCEL", resource_type="invoice",
                     resource_id=invoice.id, visit_id=invoice.visit_id, new_value={"approval_request_id": str(req.id)},
                     reason=payload.reason)
        await session.commit()
        return JSONResponse(status_code=202, content={"approval_request": jsonable_encoder(ApprovalRequestRead.model_validate(req))})

    if invoice.pharmacy_dispense_id:
        dispense = await session.get(PharmacyDispense, invoice.pharmacy_dispense_id)
        if dispense is None:
            raise HTTPException(status_code=409, detail="Pharmacy dispense linked to invoice was not found")
        try:
            await release_dispense_reservations(
                session,
                dispense_id=dispense.id,
                tenant_id=dispense.tenant_id,
                facility_id=dispense.facility_id,
                released_by=uuid.UUID(str(current_user["sub"])),
                reason=payload.reason,
            )
        except ValueError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    user_id = uuid.UUID(str(current_user["sub"]))
    try:
        billing_controls.mark_cancelled(invoice, cancelled_by=user_id, approved_by=user_id, reason=payload.reason.strip())
    except billing_controls.BillingControlError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    await follow_bill(session, invoice, current_user)   # HMS-R007
    record_audit(
        session,
        current_user=current_user,
        action="CANCEL",
        resource_type="invoice",
        resource_id=invoice.id,
        visit_id=invoice.visit_id,
        old_value={"status": old_status},
        new_value={"status": "cancelled"},
        reason=payload.reason,
    )
    if invoice.source == "pharmacy_dispense":
        record_audit(session, current_user=current_user, action="PHARMACY_BILLING_CANCELLED", resource_type="invoice", resource_id=invoice.id, visit_id=invoice.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(invoice.pharmacy_dispense_id), "old_status": old_status, "new_status": "cancelled", "reason": payload.reason})
        record_audit(session, current_user=current_user, action="PHARMACY_RESERVATION_RELEASED_FOR_BILLING_CANCELLATION", resource_type="pharmacy_dispense", resource_id=invoice.pharmacy_dispense_id, visit_id=invoice.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(invoice.pharmacy_dispense_id), "reason": payload.reason})
    await session.commit()
    await session.refresh(invoice)
    return invoice


@router.post("/{invoice_id}/sync-payment", response_model=InvoiceRead)
async def sync_razorpay_payment(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "hospital_admin")),
):
    """
    Fallback for missed webhooks (ngrok down, stale URL, etc.).
    Calls the Razorpay API directly to check if the order was paid,
    and updates the invoice + visit if so.
    """
    invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())  # A-50: one payment at a time
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.source == "pharmacy_dispense":
        await _require_pharmacy_permission(session, current_user, "PHARMACY_BILLING_VERIFY")
    if invoice.status == "paid":
        # Invoice already paid — keep the OPD lifecycle canonical and do not mutate
        # visit.status through legacy billing-state repair logic.
        return invoice
    if not invoice.razorpay_order_id:
        raise HTTPException(status_code=400, detail="No Razorpay order linked to this invoice")

    keys = await tenant_razorpay_keys(session, current_user.get("tenant_schema"), invoice.payment_account or HOSPITAL)
    if keys is None:
        raise HTTPException(status_code=409, detail=_PAYMENTS_NOT_CONFIGURED)
    payment = await asyncio.to_thread(fetch_order_payments, order_id=invoice.razorpay_order_id,
                                      key_id=keys.key_id, key_secret=keys.key_secret)
    if not payment:
        raise HTTPException(status_code=402, detail="No captured payment found on Razorpay for this order")

    amount = (Decimal(str(payment["amount"])) / 100) if payment.get("amount") is not None else invoice.balance
    try:
        recorded = await apply_payment(session, invoice, amount=amount,
                                       payment_method=str(payment.get("method") or "razorpay"),
                                       transaction_reference=payment.get("id"), gateway="razorpay")
    except PaymentRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if recorded is not None:
        invoice.razorpay_payment_id = payment.get("id")

    await _authorize_linked_pharmacy_dispense(invoice, session, current_user=current_user)

    await session.commit()
    await session.refresh(invoice)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "pos:payment", {
        "event": "payment_success",
        "razorpay_order_id": invoice.razorpay_order_id,
        "razorpay_payment_id": invoice.razorpay_payment_id,
        "payment_method": invoice.payment_method,
    })
    logger.info("Payment synced manually: invoice=%s order=%s", invoice_id, invoice.razorpay_order_id)
    return invoice


@router.post("/{invoice_id}/resend-pos", response_model=InvoiceRead)
async def resend_pos_request(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "billing_officer", "nurse", "hospital_admin")),
):
    """
    Send the payment request of a bill to the kiosk screen, again or (HMS-R044) for the first time.

    A bill without an online order, or whose order is paid while money is still owed, gets a new order for its balance
    in its department's account.
    """
    invoice = await _locked_invoice(session, invoice_id)
    if invoice.status == "paid":
        raise HTTPException(status_code=400, detail="Invoice already paid")
    if invoice.status in CLOSED_INVOICE_STATUSES or invoice.balance <= 0:
        raise HTTPException(status_code=400, detail="Nothing is owed on this bill")
    needs_order = not invoice.razorpay_order_id or invoice.razorpay_payment_id is not None
    if needs_order:
        await ensure_feature_enabled("razorpay", current_user, session)

    visit = await session.get(Visit, invoice.visit_id)
    patient = await session.get(Patient, visit.patient_id) if visit else None

    tenant = current_user.get("tenant_schema", "public")
    
    # Validate Razorpay is configured for this hospital
    account = await account_for(session, tenant, invoice) if needs_order else invoice.payment_account or HOSPITAL
    keys = await tenant_razorpay_keys(session, tenant, account)
    if keys is None:
        logger.error("Razorpay payment requested but no Razorpay connection is configured for tenant %s", tenant)
        raise HTTPException(status_code=409, detail=_PAYMENTS_NOT_CONFIGURED)
    if needs_order:     # the bill stays locked meanwhile, so two clicks make one order
        order = await asyncio.to_thread(
            create_razorpay_order, amount_rupees=float(invoice.balance), receipt=str(invoice.id)[:40],
            key_id=keys.key_id, key_secret=keys.key_secret,
            notes={"tenant_schema": tenant, "invoice_id": str(invoice.id)})
        if not order:
            raise HTTPException(status_code=502, detail="Razorpay did not accept the payment request. Try again, or take the payment at the counter")
        invoice.razorpay_order_id, invoice.payment_account, invoice.razorpay_payment_id = order["id"], account, None
    await session.commit()
    await session.refresh(invoice)
    
    broadcast_payload = {
        "event": "payment_request",
        "razorpay_key_id": keys.key_id,
        "razorpay_order_id": invoice.razorpay_order_id,
        "invoice_id": str(invoice.id),
        "amount": int(invoice.balance * 100),
        "amount_display": f"₹{invoice.balance:.0f}",
        "patient_name": f"{patient.first_name} {patient.last_name}".strip() if patient else "Patient",
        "uhid": invoice.uhid or "",
        "description": invoice.line_items[0]["description"] if invoice.line_items else "Consultation Fee",
    }
    
    logger.info(
        "Broadcasting to pos:payment - Payload: %s",
        json.dumps({
            "event": broadcast_payload.get("event"),
            "razorpay_key_id": broadcast_payload.get("razorpay_key_id"),
            "razorpay_order_id": broadcast_payload.get("razorpay_order_id"),
            "invoice_id": broadcast_payload.get("invoice_id"),
            "tenant": tenant,
        })
    )
    
    await ws_manager.broadcast(tenant, "pos:payment", broadcast_payload)
    logger.info("POS payment request re-sent: invoice=%s", invoice_id)
    return invoice


@router.post("/{invoice_id}/admit-patient", response_model=InvoiceRead)
async def admit_patient_manually(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("receptionist", "nurse", "hospital_admin", "super_admin")),
):
    """
    Nurse manually marks an invoice as paid (cash collected at desk)
    and advances the visit from pre_billing → registered so it appears
    in the nurse vitals queue.
    """
    invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())  # A-50: one payment at a time
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.status == "paid":
        return invoice
    if invoice.status in CLOSED_INVOICE_STATUSES:
        raise HTTPException(status_code=409, detail=f"Invoice is {invoice.status}")

    # A-14: the cash collected is recorded as a payment of the balance, so the bill's paid amount is right
    # when later charges (lab, procedures) are added to it.
    if invoice.balance > 0:
        try:
            shift = await require_open_shift(session, current_user)  # A-16
        except ShiftError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        await apply_payment(session, invoice, amount=invoice.balance, payment_method="cash", shift=shift)
    else:
        invoice.payment_method = "cash"
        invoice.status = "paid"
        invoice.paid_at = datetime.now(timezone.utc)
        emit_invoice_paid(session, invoice)
        await follow_bill(session, invoice, current_user)   # HMS-R007

    await _authorize_linked_pharmacy_dispense(
        invoice,
        session,
        confirmed_by=uuid.UUID(str(current_user["sub"])),
    )

    await session.commit()
    await session.refresh(invoice)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "visit:update", {
        "event": "invoice_paid",
        "invoice_id": str(invoice.id),
        "visit_id": str(invoice.visit_id),
    })
    logger.info("Patient manually admitted by nurse: invoice=%s", invoice_id)
    return invoice


@webhook_router.post("/razorpay/webhook", include_in_schema=True, status_code=200)
async def razorpay_webhook(request: Request):
    raise HTTPException(
        status_code=410,
        detail="Use the tenant integration webhook endpoint configured for this provider connection",
    )


# ── A-15: discounts, approvals, credit notes ──────────────────────────────────

async def _refund_channel(session: AsyncSession, invoice: Invoice, current_user: dict, method: str | None = None):
    """A-50: money handed back at a counter needs the refunder's open cash shift (share-locked until commit)."""
    channel = await billing_controls.refund_channel(session, invoice, method)
    shift = None
    if channel.at_counter and invoice.status in ("paid", "partially_paid"):
        try:
            shift = await require_open_shift(session, current_user)
        except ShiftError as exc:
            raise HTTPException(status_code=exc.status_code, detail="Open a cash shift before refunding at the counter") from exc
    return channel, shift


async def _locked_invoice(session: AsyncSession, invoice_id: uuid.UUID) -> Invoice:
    invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def _unchanged(invoice: Invoice, expected_refunded: Decimal | None) -> None:
    """HMS-R042: a second click, or a retry after a lost answer, never returns the money twice."""
    if expected_refunded is not None and expected_refunded != Decimal(str(invoice.refunded_amount or 0)):
        raise HTTPException(status_code=409, detail=BILL_CHANGED)


async def _controls(coro):
    try:
        return await coro
    except billing_controls.BillingControlError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


_BILLING_ROLES = ("receptionist", "billing_officer", "hospital_admin")


@router.get("/discount-limits", response_model=List[DiscountLimitRead])
async def list_discount_limits(
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(*_BILLING_ROLES)),
):
    return (await session.execute(select(DiscountLimit).order_by(DiscountLimit.role))).scalars().all()


@router.put("/discount-limits/{role}", response_model=DiscountLimitRead)
async def set_discount_limit(
    role: str,
    payload: DiscountLimitWrite,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    if role in billing_controls.UNLIMITED_ROLES:
        raise HTTPException(status_code=422, detail="A hospital admin has no discount limit")
    row = await session.scalar(select(DiscountLimit).where(DiscountLimit.role == role))
    old = {"max_percent": str(row.max_percent), "max_amount": str(row.max_amount)} if row else None
    if row is None:
        row = DiscountLimit(id=uuid.uuid4(), role=role)
        session.add(row)
    row.max_percent, row.max_amount = payload.max_percent, payload.max_amount
    row.updated_by = uuid.UUID(str(current_user["sub"]))
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="discount_limit",
                 resource_id=row.id, old_value=old,
                 new_value={"role": role, "max_percent": str(payload.max_percent), "max_amount": str(payload.max_amount)})
    await session.commit()
    await session.refresh(row)
    return row


@router.post("/{invoice_id}/discount-requests", response_model=ApprovalRequestRead, status_code=status.HTTP_201_CREATED)
async def request_invoice_discount(
    invoice_id: uuid.UUID,
    payload: DiscountRequestCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role(*_BILLING_ROLES)),
):
    """Discount within your limit: applied now (status APPROVED). Above it: PENDING until an approver decides."""
    invoice = await _locked_invoice(session, invoice_id)
    old = {"discount": str(invoice.discount), "total": str(invoice.total)}
    req = await _controls(billing_controls.request_discount(session, invoice, current_user, amount=payload.amount,
                                                            percent=payload.percent, reason=payload.reason))
    record_audit(session, current_user=current_user,
                 action="DISCOUNT" if req.status == "APPROVED" else "REQUEST_DISCOUNT",
                 resource_type="invoice", resource_id=invoice.id, visit_id=invoice.visit_id, old_value=old,
                 new_value={"approval_request_id": str(req.id), "amount": str(req.amount), "percent": str(req.percent),
                            "status": req.status, "discount": str(invoice.discount), "total": str(invoice.total)},
                 reason=payload.reason)
    await session.commit()
    await session.refresh(req)
    return req


@router.get("/approval-requests", response_model=List[ApprovalRequestItem])
async def list_approval_requests(
    status_filter: str | None = Query(default="PENDING", alias="status"),
    invoice_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(*_BILLING_ROLES)),
):
    stmt = select(BillingApprovalRequest).order_by(BillingApprovalRequest.requested_at.desc())
    if status_filter:
        stmt = stmt.where(BillingApprovalRequest.status == status_filter.upper())
    if invoice_id:
        stmt = stmt.where(BillingApprovalRequest.invoice_id == invoice_id)
    return await billing_worklist.with_bills(session, (await session.execute(stmt.limit(200))).scalars().all())


async def _decide(request_id: uuid.UUID, approve: bool, payload: ApprovalDecision, session: AsyncSession,
                  current_user: dict) -> BillingApprovalRequest:
    req = await session.scalar(select(BillingApprovalRequest).where(BillingApprovalRequest.id == request_id).with_for_update())
    if req is None:
        raise HTTPException(status_code=404, detail="Approval request not found")
    invoice = await _locked_invoice(session, req.invoice_id)
    old = {"status": invoice.status, "discount": str(invoice.discount), "total": str(invoice.total)}
    await _controls(billing_controls.decide(session, req, invoice, current_user, approve=approve, note=payload.note))
    record_audit(session, current_user=current_user, action=f"{'APPROVE' if approve else 'REJECT'}_{req.kind}",
                 resource_type="invoice", resource_id=invoice.id, visit_id=invoice.visit_id, old_value=old,
                 new_value={"approval_request_id": str(req.id), "status": invoice.status,
                            "discount": str(invoice.discount), "total": str(invoice.total)},
                 reason=payload.note)
    await session.commit()
    await session.refresh(req)
    return req


@router.post("/approval-requests/{request_id}/approve", response_model=ApprovalRequestRead)
async def approve_request(
    request_id: uuid.UUID,
    payload: ApprovalDecision,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    return await _decide(request_id, True, payload, session, current_user)


@router.post("/approval-requests/{request_id}/reject", response_model=ApprovalRequestRead)
async def reject_request(
    request_id: uuid.UUID,
    payload: ApprovalDecision,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    return await _decide(request_id, False, payload, session, current_user)


@router.post("/{invoice_id}/credit-notes", response_model=CreditNoteRead, status_code=status.HTTP_201_CREATED)
async def create_credit_note(
    invoice_id: uuid.UUID,
    payload: CreditNoteCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    """Credit note and refund for part of a paid bill (per line), or everything still refundable (no lines)."""
    invoice = await _locked_invoice(session, invoice_id)
    if invoice.source == "pharmacy_dispense":
        await _require_pharmacy_permission(session, current_user, "PHARMACY_BILLING_PAYMENT")
    _unchanged(invoice, payload.expected_refunded)
    lines = [(li.invoice_line_id, li.amount) for li in payload.lines] if payload.lines else None
    channel, shift = await _refund_channel(session, invoice, current_user, payload.refund_method)
    note = await _controls(billing_controls.issue_credit_note(session, invoice, current_user, reason=payload.reason,
                                                              lines=lines, payment_method=channel.payment_method,
                                                              shift=shift))
    record_audit(session, current_user=current_user, action="CREDIT_NOTE", resource_type="invoice",
                 resource_id=invoice.id, visit_id=invoice.visit_id,
                 new_value={"credit_note": note.credit_note_number, "total": str(note.total),
                            "refunded_amount": str(invoice.refunded_amount), "status": invoice.status},
                 reason=payload.reason)
    await session.commit()
    return await _credit_note_read(session, note.id)


@router.post("/refunds/{refund_id}/retry", response_model=RefundPartRead)
async def retry_refund(
    refund_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    """HMS-R044: send a refund that Razorpay refused, or did not answer, once more."""
    return await payment_refunds.send_again(session, refund_id, current_user)


@router.post("/refunds/{refund_id}/returned-by-hand", response_model=RefundPartRead)
async def refund_returned_by_hand(
    refund_id: uuid.UUID,
    payload: RefundByHand,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("billing_officer", "hospital_admin")),
):
    """HMS-R044: a failed refund was returned in another way (in Razorpay itself, by bank transfer); ``note`` says how."""
    return await payment_refunds.returned_by_hand(session, refund_id, current_user, payload.note)


@router.get("/{invoice_id}/credit-notes", response_model=List[CreditNoteRead])
async def list_credit_notes(
    invoice_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role(*_BILLING_ROLES)),
):
    ids = (await session.execute(select(CreditNote.id).where(CreditNote.invoice_id == invoice_id)
                                 .order_by(CreditNote.created_at))).scalars().all()
    return [await _credit_note_read(session, note_id) for note_id in ids]


async def _credit_note_read(session: AsyncSession, note_id: uuid.UUID) -> dict:
    note = await session.get(CreditNote, note_id)
    lines = (await session.execute(select(CreditNoteLine).where(CreditNoteLine.credit_note_id == note_id))).scalars().all()
    refunds = list(await session.scalars(select(Refund).where(Refund.credit_note_id == note_id).order_by(Refund.amount.desc(), Refund.id)))
    refund = refunds[0] if refunds else None
    return {**CreditNoteRead.model_validate(note, from_attributes=True).model_dump(exclude={"lines", "refund_id", "refunds"}),
            "lines": lines, "refund_id": refund.id if refund else None,
            "refunds": refunds, "refund_amount": sum((r.amount for r in refunds), Decimal("0")) if refund else None, "refund_method": refund.payment_method if refund else None}
