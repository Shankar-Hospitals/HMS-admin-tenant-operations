"""
Pharmacy Queue API — dispense prescribed medicines to patients.
"""
import asyncio
import json
import logging
import uuid
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.dependencies import get_facility_id
from app.core.dependencies import ensure_feature_enabled, require_permission, require_role, require_feature
from app.core.razorpay_service import create_razorpay_order, fetch_order_payments
from app.services import patient_labels, stock_adjustments, worklist
from app.services.hospital_day import hospital_today, start_of_day
from app.services.razorpay_keys import HOSPITAL, PHARMACY, account_for, department_account, tenant_razorpay_keys
from app.db.engine import get_session
from app.models.tenant.dosage_form import DosageForm
from app.models.tenant.doctor import Doctor
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.goods_receipt import GoodsReceipt, GoodsReceiptItem
from app.models.tenant.hospital_formulary import HospitalFormulary
from app.models.tenant.invoice import Invoice
from app.services.pharmacy_supply import LinePlan, dispense_lines, prepare_supply
from app.services.tariff import tenant_today
from app.services.invoice_lines import add_lines, pharmacy_line_inputs
from app.services.billing_controls import BillingControlError, mark_cancelled, refund_channel
from app.services.cash_shifts import ShiftError, require_open_shift
from app.services.invoice_payments import PaymentRejected, apply_payment
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_dispense import PharmacyDispense, PharmacyDispenseItem, PharmacyStockReservation
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.prescription import Prescription
from app.models.tenant.route import Route
from app.models.tenant.supplier import Supplier
from app.models.tenant.purchase_order import PurchaseOrder, PurchaseOrderItem
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.invoice import InvoiceRead, PharmacyBillCreate
from app.schemas.pharmacy import FormularyMedicineSearchResult, OutsidePurchaseCreate, PharmacyAllocationRequest, PharmacySupplyPlan, PharmacyCurrentDispense, PharmacyDispenseConfirm, PharmacyDispenseItemRead, PharmacyDispenseRead, PharmacyDispenseStart, PharmacyQueueRead, PharmacyReservationRead, PharmacyReservationRelease, PharmacyStatusUpdate, PharmacySubstitutionCreate, SupplierCreate, SupplierImportItem, SupplierRead, SupplierUpdate
from app.schemas.purchase_order import PurchaseOrderCreate, PurchaseOrderRead, PurchaseOrderUpdate
from app.schemas.goods_receipt import GoodsReceiptCreate, GoodsReceiptItemCreate, GoodsReceiptItemRead, GoodsReceiptRead
from app.schemas.inventory import InventoryBalanceRead, InventoryBatchRead, InventoryReconciliationRead, PharmacyLocationCreate, PharmacyLocationRead, StockAdjustmentCreate, StockAdjustmentDecision, StockAdjustmentRead, StockTransactionRead
from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.pharmacy_location import PharmacyLocation
from app.models.tenant.stock_adjustment_request import StockAdjustmentRequest
from app.models.tenant.stock_transaction import StockTransaction
from app.services.inventory_service import get_fefo_batches_for_medicine, get_location_medicine_balance, reconcile_inventory_batch
from app.services.facility_service import FacilityError, resolve_facility_id
from app.services.notifications import TemplateKey, hospital_context, send_notification
from app.services.inventory_service import create_inventory_from_grn_item
from app.services.visit_workflow import VisitTransitionSource, VisitWorkflowService
from app.websocket.manager import ws_manager
from app.services.audit_service import record_audit
from app.services.patient_routing import follow_pharmacy
from app.services.pharmacy_dispensing import approve_pharmacy_substitution, authorize_pharmacy_billing, confirm_dispense_stock_consumption, confirm_full_internal_fulfillment, confirm_outside_purchase_fulfillment, confirm_partial_internal_fulfillment, create_stock_reservations, current_dispense, given_before, propose_pharmacy_allocations, release_dispense_reservations, release_stock_reservation, resolve_billable_pharmacy_line_items, start_pharmacy_dispense, validate_billable_dispense_quantities, validate_pharmacy_dispense

logger = logging.getLogger(__name__)
_PAYMENTS_NOT_CONFIGURED = "Payments not configured: this hospital has no active Razorpay connection."

router = APIRouter(dependencies=[Depends(require_feature("pharmacy"))])

_PO_TRANSITIONS = {
    "DRAFT": {"SUBMITTED", "CANCELLED"},
    "SUBMITTED": {"APPROVED", "REJECTED", "CANCELLED"},
    "APPROVED": {"SENT", "CANCELLED"},
    "SENT": {"PARTIALLY_RECEIVED", "FULLY_RECEIVED", "CANCELLED"},
    "PARTIALLY_RECEIVED": {"FULLY_RECEIVED", "CANCELLED"},
    "FULLY_RECEIVED": {"CLOSED"},
    "REJECTED": set(),
    "CANCELLED": set(),
    "CLOSED": set(),
}

_GRN_TRANSITIONS = {
    "DRAFT": {"PARTIALLY_RECEIVED", "FULLY_RECEIVED", "REJECTED", "CANCELLED"},
    "PARTIALLY_RECEIVED": set(),
    "FULLY_RECEIVED": set(),
    "REJECTED": set(),
    "CANCELLED": set(),
}


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def _validate_po_references(session: AsyncSession, payload: PurchaseOrderCreate | PurchaseOrderUpdate) -> Supplier:
    supplier = await session.get(Supplier, payload.supplier_id)
    if not supplier or not supplier.is_active:
        raise HTTPException(status_code=422, detail="Supplier is missing or inactive")
    if payload.items is not None:
        for item in payload.items:
            product = await session.get(MedicineProduct, item.medicine_product_id)
            if not product or not product.is_active:
                raise HTTPException(status_code=422, detail="Medicine product is missing or inactive")
    return supplier


def _calculate_po_items(items) -> tuple[list[dict], Decimal, Decimal, Decimal, Decimal]:
    calculated = []
    subtotal = Decimal("0")
    discount_amount = Decimal("0")
    tax_amount = Decimal("0")
    for item in items:
        base = item.ordered_quantity * item.unit_purchase_price
        discount = _money(base * item.discount_percent / Decimal("100"))
        taxable = _money(base - discount)
        tax = _money(taxable * item.gst_percent / Decimal("100"))
        line_total = _money(taxable + tax)
        subtotal += base
        discount_amount += discount
        tax_amount += tax
        calculated.append({
            **item.model_dump(),
            "taxable_amount": taxable,
            "tax_amount": tax,
            "line_total": line_total,
            "received_quantity": Decimal("0"),
        })
    return calculated, _money(subtotal), _money(discount_amount), _money(tax_amount), _money(subtotal - discount_amount + tax_amount)


def _po_values(order: PurchaseOrder) -> dict:
    return {
        "po_number": order.po_number,
        "supplier_id": str(order.supplier_id),
        "status": order.status,
        "subtotal": str(order.subtotal),
        "discount_amount": str(order.discount_amount),
        "tax_amount": str(order.tax_amount),
        "total_amount": str(order.total_amount),
    }


@router.get("/purchase-orders", response_model=List[PurchaseOrderRead])
async def list_purchase_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    supplier_id: Optional[uuid.UUID] = None,
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_permission("PHARMACY_PO_VIEW")),
):
    stmt = select(PurchaseOrder).options(selectinload(PurchaseOrder.items)).order_by(PurchaseOrder.created_at.desc()).limit(limit)
    if status_filter:
        stmt = stmt.where(PurchaseOrder.status == status_filter.upper())
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    return (await session.execute(stmt)).scalars().all()


@router.get("/purchase-orders/{po_id}", response_model=PurchaseOrderRead)
async def get_purchase_order(po_id: uuid.UUID, session: AsyncSession = Depends(get_session), _: dict = Depends(require_permission("PHARMACY_PO_VIEW"))):
    order = (await session.execute(select(PurchaseOrder).options(selectinload(PurchaseOrder.items)).where(PurchaseOrder.id == po_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    return order


@router.post("/purchase-orders", response_model=PurchaseOrderRead, status_code=201)
async def create_purchase_order(payload: PurchaseOrderCreate, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_permission("PHARMACY_PO_CREATE"))):
    today = await hospital_today(session)
    payload.po_date = payload.po_date or today
    if payload.required_by_date and payload.required_by_date < payload.po_date:
        raise HTTPException(status_code=422, detail="required_by_date cannot be before po_date")
    if payload.po_date > today:
        raise HTTPException(status_code=422, detail="po_date cannot be in the future")
    await _validate_po_references(session, payload)
    calculated, subtotal, discount, tax, total = _calculate_po_items(payload.items)
    now = datetime.now(timezone.utc)
    order = PurchaseOrder(
        po_number=f"PO-{now:%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        supplier_id=payload.supplier_id,
        po_date=payload.po_date,
        required_by_date=payload.required_by_date,
        notes=payload.notes,
        status="DRAFT",
        subtotal=subtotal,
        discount_amount=discount,
        tax_amount=tax,
        total_amount=total,
        created_by_user_id=uuid.UUID(current_user["sub"]),
        updated_by_user_id=uuid.UUID(current_user["sub"]),
    )
    order.items = [PurchaseOrderItem(**item) for item in calculated]
    session.add(order)
    await session.flush()
    record_audit(session, current_user=current_user, action="CREATE", resource_type="purchase_order", resource_id=order.id, new_value=_po_values(order))
    await session.commit()
    loaded = await session.execute(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(PurchaseOrder.id == order.id)
    )
    return loaded.scalar_one()


@router.put("/purchase-orders/{po_id}", response_model=PurchaseOrderRead)
async def update_purchase_order(po_id: uuid.UUID, payload: PurchaseOrderUpdate, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_permission("PHARMACY_PO_EDIT"))):
    order = (await session.execute(select(PurchaseOrder).options(selectinload(PurchaseOrder.items)).where(PurchaseOrder.id == po_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.status != "DRAFT":
        raise HTTPException(status_code=409, detail="Only draft purchase orders can be edited")
    if payload.po_date and payload.po_date > await hospital_today(session):
        raise HTTPException(status_code=422, detail="po_date cannot be in the future")
    if payload.po_date and payload.required_by_date and payload.required_by_date < payload.po_date:
        raise HTTPException(status_code=422, detail="required_by_date cannot be before po_date")
    supplier_id = payload.supplier_id or order.supplier_id
    if payload.items is not None:
        await _validate_po_references(session, payload)
        calculated, subtotal, discount, tax, total = _calculate_po_items(payload.items)
        order.items = [PurchaseOrderItem(**item) for item in calculated]
        order.subtotal, order.discount_amount, order.tax_amount, order.total_amount = subtotal, discount, tax, total
    else:
        await _validate_po_references(session, PurchaseOrderUpdate(supplier_id=supplier_id))
    old_value = _po_values(order)
    order.supplier_id = supplier_id
    for field in ("po_date", "required_by_date", "notes"):
        value = getattr(payload, field)
        if value is not None:
            setattr(order, field, value)
    order.updated_by_user_id = uuid.UUID(current_user["sub"])
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="purchase_order", resource_id=order.id, old_value=old_value, new_value=_po_values(order))
    await session.commit()
    return await _reload_purchase_order(session, order.id)


async def _reload_purchase_order(session: AsyncSession, po_id: uuid.UUID) -> PurchaseOrder:
    """Re-read an order (and its items) after commit, for the response.

    ``updated_at`` is set by the database on UPDATE, so SQLAlchemy expires it after the flush; returning the
    in-memory object made the response serializer lazy-load it outside the async context (MissingGreenlet → 500)
    even though the change was already committed.
    """
    return (await session.execute(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(PurchaseOrder.id == po_id)
        .execution_options(populate_existing=True)
    )).scalar_one()


async def _transition_purchase_order(po_id: uuid.UUID, target: str, session: AsyncSession, current_user: dict, reason: Optional[str] = None):
    order = (await session.execute(select(PurchaseOrder).options(selectinload(PurchaseOrder.items)).where(PurchaseOrder.id == po_id))).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if target not in _PO_TRANSITIONS.get(order.status, set()):
        raise HTTPException(status_code=409, detail=f"Cannot transition purchase order from {order.status} to {target}")
    if target == "SUBMITTED" and not order.items:
        raise HTTPException(status_code=422, detail="Purchase order must contain at least one item")
    old_value = _po_values(order)
    order.status = target
    if target == "APPROVED":
        order.approved_by_user_id = uuid.UUID(current_user["sub"])
        order.approved_at = datetime.now(timezone.utc)
    if target == "SENT":
        order.sent_at = datetime.now(timezone.utc)
    record_audit(session, current_user=current_user, action=target, resource_type="purchase_order", resource_id=order.id, old_value=old_value, new_value=_po_values(order), reason=reason)
    await session.commit()
    return await _reload_purchase_order(session, order.id)


@router.post("/purchase-orders/{po_id}/submit", response_model=PurchaseOrderRead)
async def submit_purchase_order(po_id: uuid.UUID, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_permission("PHARMACY_PO_SUBMIT"))):
    return await _transition_purchase_order(po_id, "SUBMITTED", session, current_user)


@router.post("/purchase-orders/{po_id}/approve", response_model=PurchaseOrderRead)
async def approve_purchase_order(po_id: uuid.UUID, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_permission("PHARMACY_PO_APPROVE"))):
    return await _transition_purchase_order(po_id, "APPROVED", session, current_user)


@router.post("/purchase-orders/{po_id}/send", response_model=PurchaseOrderRead)
async def send_purchase_order(po_id: uuid.UUID, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_permission("PHARMACY_PO_SEND"))):
    return await _transition_purchase_order(po_id, "SENT", session, current_user)


@router.post("/purchase-orders/{po_id}/reject", response_model=PurchaseOrderRead)
async def reject_purchase_order(po_id: uuid.UUID, reason: Optional[str] = None, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_permission("PHARMACY_PO_APPROVE"))):
    if not reason or not reason.strip():
        raise HTTPException(status_code=422, detail="Rejection reason is required")
    return await _transition_purchase_order(po_id, "REJECTED", session, current_user, reason.strip())


@router.post("/purchase-orders/{po_id}/cancel", response_model=PurchaseOrderRead)
async def cancel_purchase_order(po_id: uuid.UUID, reason: Optional[str] = None, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_permission("PHARMACY_PO_CANCEL"))):
    if not reason or not reason.strip():
        raise HTTPException(status_code=422, detail="Cancellation reason is required")
    return await _transition_purchase_order(po_id, "CANCELLED", session, current_user, reason.strip())


def _goods_receipt_values(receipt: GoodsReceipt) -> dict:
    return {
        "grn_number": receipt.grn_number,
        "purchase_order_id": str(receipt.purchase_order_id),
        "supplier_id": str(receipt.supplier_id),
        "facility_id": str(receipt.facility_id) if receipt.facility_id else None,
        "pharmacy_location_id": str(receipt.pharmacy_location_id) if receipt.pharmacy_location_id else None,
        "status": receipt.status,
        "subtotal": str(receipt.subtotal),
        "tax_amount": str(receipt.tax_amount),
        "total_amount": str(receipt.total_amount),
    }


async def _load_goods_receipt(session: AsyncSession, grn_id: uuid.UUID) -> GoodsReceipt:
    receipt = (await session.execute(
        select(GoodsReceipt)
        .options(selectinload(GoodsReceipt.items))
        .where(GoodsReceipt.id == grn_id)
    )).scalar_one_or_none()
    if not receipt:
        raise HTTPException(status_code=404, detail="Goods receipt not found")
    return receipt


def _calculate_grn_totals(items: list[GoodsReceiptItem]) -> tuple[Decimal, Decimal, Decimal]:
    subtotal = Decimal("0")
    tax = Decimal("0")
    for item in items:
        subtotal += item.taxable_amount
        tax += item.tax_amount
    return _money(subtotal), _money(tax), _money(subtotal + tax)


async def _posted_received_quantity(session: AsyncSession, po_item_id: uuid.UUID) -> Decimal:
    result = await session.scalar(
        select(func.coalesce(func.sum(GoodsReceiptItem.received_quantity), 0))
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptItem.goods_receipt_id)
        .where(
            GoodsReceiptItem.purchase_order_item_id == po_item_id,
            GoodsReceipt.status.in_(("PARTIALLY_RECEIVED", "FULLY_RECEIVED")),
        )
    )
    return Decimal(str(result or 0))


@router.get("/grn", response_model=List[GoodsReceiptRead])
async def list_goods_receipts(
    status_filter: Optional[str] = Query(None, alias="status"),
    purchase_order_id: Optional[uuid.UUID] = None,
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_permission("PHARMACY_GRN_VIEW")),
):
    stmt = select(GoodsReceipt).options(selectinload(GoodsReceipt.items)).order_by(GoodsReceipt.created_at.desc()).limit(limit)
    if status_filter:
        stmt = stmt.where(GoodsReceipt.status == status_filter.upper())
    if purchase_order_id:
        stmt = stmt.where(GoodsReceipt.purchase_order_id == purchase_order_id)
    return (await session.execute(stmt)).scalars().all()


@router.get("/grn/{grn_id}", response_model=GoodsReceiptRead)
async def get_goods_receipt(
    grn_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_permission("PHARMACY_GRN_VIEW")),
):
    return await _load_goods_receipt(session, grn_id)


@router.post("/grn", response_model=GoodsReceiptRead, status_code=201)
async def create_goods_receipt(
    payload: GoodsReceiptCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_GRN_CREATE")),
):
    order = await session.get(PurchaseOrder, payload.purchase_order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if order.status not in {"SENT", "PARTIALLY_RECEIVED"}:
        raise HTTPException(status_code=409, detail="Goods receipt requires a sent or partially received purchase order")
    today = await hospital_today(session)
    payload.received_date = payload.received_date or today
    if payload.received_date > today:
        raise HTTPException(status_code=422, detail="received_date cannot be in the future")
    supplier = await session.get(Supplier, order.supplier_id)
    if not supplier or not supplier.is_active:
        raise HTTPException(status_code=422, detail="Purchase order supplier is missing or inactive")
    if payload.supplier_invoice_number:
        duplicate_invoice = await session.scalar(
            select(GoodsReceipt.id).where(
                GoodsReceipt.supplier_id == order.supplier_id,
                GoodsReceipt.supplier_invoice_number == payload.supplier_invoice_number.strip(),
                GoodsReceipt.supplier_invoice_date == payload.supplier_invoice_date,
                GoodsReceipt.status.not_in(("REJECTED", "CANCELLED")),
            )
        )
        if duplicate_invoice:
            raise HTTPException(status_code=409, detail="Supplier invoice has already been received")
    active_grn = await session.scalar(
        select(GoodsReceipt.id).where(
            GoodsReceipt.purchase_order_id == order.id,
            GoodsReceipt.status == "DRAFT",
        )
    )
    if active_grn:
        raise HTTPException(status_code=409, detail="An active goods receipt already exists for this purchase order")
    now = datetime.now(timezone.utc)
    receipt = GoodsReceipt(
        grn_number=f"GRN-{now:%Y%m%d}-{uuid.uuid4().hex[:8].upper()}",
        purchase_order_id=order.id,
        supplier_id=order.supplier_id,
        facility_id=payload.facility_id,
        pharmacy_location_id=payload.pharmacy_location_id,
        supplier_invoice_number=payload.supplier_invoice_number,
        supplier_invoice_date=payload.supplier_invoice_date,
        received_date=payload.received_date,
        received_by_user_id=uuid.UUID(current_user["sub"]),
        status="DRAFT",
        notes=payload.notes,
        created_by_user_id=uuid.UUID(current_user["sub"]),
        updated_by_user_id=uuid.UUID(current_user["sub"]),
    )
    session.add(receipt)
    await session.flush()
    record_audit(session, current_user=current_user, action="CREATE", resource_type="goods_receipt", resource_id=receipt.id, new_value=_goods_receipt_values(receipt))
    await session.commit()
    return await _load_goods_receipt(session, receipt.id)


@router.post("/grn/{grn_id}/items", response_model=GoodsReceiptItemRead, status_code=201)
async def receive_goods_receipt_item(
    grn_id: uuid.UUID,
    payload: GoodsReceiptItemCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_GRN_RECEIVE")),
):
    receipt = await _load_goods_receipt(session, grn_id)
    if receipt.status != "DRAFT":
        raise HTTPException(status_code=409, detail="Only draft goods receipts can receive items")
    po_item = await session.get(PurchaseOrderItem, payload.purchase_order_item_id)
    if not po_item or po_item.purchase_order_id != receipt.purchase_order_id:
        raise HTTPException(status_code=422, detail="Purchase order item does not belong to this purchase order")
    product = await session.get(MedicineProduct, po_item.medicine_product_id)
    if not product or not product.is_active:
        raise HTTPException(status_code=422, detail="Medicine product is missing or inactive")
    if payload.manufacturing_date and payload.manufacturing_date > receipt.received_date:
        raise HTTPException(status_code=422, detail="Manufacturing date cannot be after the received date")
    if payload.expiry_date <= receipt.received_date:
        raise HTTPException(status_code=422, detail="Expiry date must be after the received date")
    if payload.manufacturing_date and payload.expiry_date <= payload.manufacturing_date:
        raise HTTPException(status_code=422, detail="Expiry date must be after the manufacturing date")
    duplicate_batch = await session.scalar(
        select(GoodsReceiptItem.id).where(
            GoodsReceiptItem.medicine_product_id == po_item.medicine_product_id,
            GoodsReceiptItem.batch_number == payload.batch_number.strip(),
            GoodsReceiptItem.expiry_date == payload.expiry_date,
        )
    )
    if duplicate_batch:
        raise HTTPException(status_code=409, detail="This batch and expiry already exists for the medicine product")
    already_received = await _posted_received_quantity(session, po_item.id)
    draft_received = sum((item.received_quantity for item in receipt.items if item.purchase_order_item_id == po_item.id), Decimal("0"))
    remaining = po_item.ordered_quantity - already_received - draft_received
    if payload.received_quantity > remaining:
        raise HTTPException(status_code=409, detail="Received quantity exceeds the remaining purchase order quantity")
    base = _money(payload.received_quantity * po_item.unit_purchase_price)
    tax = _money(base * po_item.gst_percent / Decimal("100"))
    item = GoodsReceiptItem(
        goods_receipt_id=receipt.id,
        purchase_order_item_id=po_item.id,
        medicine_product_id=po_item.medicine_product_id,
        batch_number=payload.batch_number.strip(),
        manufacturing_date=payload.manufacturing_date,
        expiry_date=payload.expiry_date,
        received_quantity=payload.received_quantity,
        free_quantity=payload.free_quantity,
        purchase_rate=po_item.unit_purchase_price,
        mrp=po_item.mrp,
        gst_percent=po_item.gst_percent,
        taxable_amount=base,
        tax_amount=tax,
        line_total=_money(base + tax),
        receiving_notes=payload.receiving_notes,
    )
    session.add(item)
    receipt.subtotal, receipt.tax_amount, receipt.total_amount = _calculate_grn_totals([*receipt.items, item])
    receipt.updated_by_user_id = uuid.UUID(current_user["sub"])
    await session.flush()
    record_audit(session, current_user=current_user, action="RECEIVE", resource_type="goods_receipt_item", resource_id=item.id, new_value={"grn_id": str(receipt.id), "po_item_id": str(po_item.id), "received_quantity": str(item.received_quantity)})
    await session.commit()
    return item


@router.post("/grn/{grn_id}/finalize", response_model=GoodsReceiptRead)
async def finalize_goods_receipt(
    grn_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_GRN_FINALIZE")),
):
    receipt = await _load_goods_receipt(session, grn_id)
    if receipt.status != "DRAFT":
        raise HTTPException(status_code=409, detail="Only draft goods receipts can be finalized")
    receipt_items = (await session.execute(
        select(GoodsReceiptItem).where(GoodsReceiptItem.goods_receipt_id == receipt.id)
    )).scalars().all()
    if not receipt_items:
        raise HTTPException(status_code=422, detail="Goods receipt must contain at least one item")
    if bool(receipt.facility_id) != bool(receipt.pharmacy_location_id):
        raise HTTPException(status_code=422, detail="facility_id and pharmacy_location_id must be provided together")
    tenant_id = current_user.get("tenant_id")
    if receipt.facility_id and not tenant_id:
        raise HTTPException(status_code=401, detail="Tenant context is required for inventory posting")
    if receipt.facility_id:
        location = await session.scalar(
            select(PharmacyLocation).where(
                PharmacyLocation.id == receipt.pharmacy_location_id,
                PharmacyLocation.tenant_id == uuid.UUID(str(tenant_id)),
                PharmacyLocation.facility_id == receipt.facility_id,
                PharmacyLocation.active == True,  # noqa: E712
            )
        )
        if location is None:
            raise HTTPException(status_code=422, detail="Pharmacy location is missing, inactive, or outside the tenant facility")
    order = (await session.execute(
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(PurchaseOrder.id == receipt.purchase_order_id)
    )).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    grouped: dict[uuid.UUID, Decimal] = {}
    for item in receipt_items:
        grouped[item.purchase_order_item_id] = grouped.get(item.purchase_order_item_id, Decimal("0")) + item.received_quantity
    complete = True
    po_items = (await session.execute(
        select(PurchaseOrderItem).where(PurchaseOrderItem.purchase_order_id == order.id)
    )).scalars().all()
    po_items_by_id = {item.id: item for item in po_items}
    for po_item_id, received_now in grouped.items():
        po_item = po_items_by_id.get(po_item_id)
        if not po_item:
            raise HTTPException(status_code=422, detail="Goods receipt item is not linked to this purchase order")
        prior = await _posted_received_quantity(session, po_item_id)
        total_received = prior + received_now
        po_item.received_quantity = total_received
        complete = complete and total_received >= po_item.ordered_quantity
    receipt.status = "FULLY_RECEIVED" if complete and len(grouped) == len(order.items) else "PARTIALLY_RECEIVED"
    order.status = "FULLY_RECEIVED" if receipt.status == "FULLY_RECEIVED" else "PARTIALLY_RECEIVED"
    receipt.updated_by_user_id = uuid.UUID(current_user["sub"])
    if receipt.facility_id:
        for item in receipt_items:
            await create_inventory_from_grn_item(
                session,
                tenant_id=uuid.UUID(str(tenant_id)),
                facility_id=receipt.facility_id,
                pharmacy_location_id=receipt.pharmacy_location_id,
                medicine_id=item.medicine_product_id,
                supplier_id=receipt.supplier_id,
                goods_receipt_id=receipt.id,
                goods_receipt_item_id=item.id,
                batch_number=item.batch_number,
                received_quantity=item.received_quantity,
                free_quantity=item.free_quantity,
                purchase_rate=item.purchase_rate,
                mrp=item.mrp,
                manufacturing_date=item.manufacturing_date,
                expiry_date=item.expiry_date,
                created_by=uuid.UUID(current_user["sub"]),
                commit=False,
            )
    record_audit(session, current_user=current_user, action="FINALIZE", resource_type="goods_receipt", resource_id=receipt.id, new_value=_goods_receipt_values(receipt))
    await session.commit()
    return await _load_goods_receipt(session, receipt.id)


@router.post("/grn/{grn_id}/reject", response_model=GoodsReceiptRead)
async def reject_goods_receipt(
    grn_id: uuid.UUID,
    reason: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_GRN_CANCEL")),
):
    receipt = await _load_goods_receipt(session, grn_id)
    if receipt.status not in {"DRAFT", "PARTIALLY_RECEIVED"}:
        raise HTTPException(status_code=409, detail="Goods receipt cannot be rejected in its current state")
    if not reason or not reason.strip():
        raise HTTPException(status_code=422, detail="Rejection reason is required")
    receipt.status = "REJECTED"
    record_audit(session, current_user=current_user, action="REJECT", resource_type="goods_receipt", resource_id=receipt.id, reason=reason.strip(), new_value=_goods_receipt_values(receipt))
    await session.commit()
    return await _load_goods_receipt(session, receipt.id)


@router.post("/grn/{grn_id}/cancel", response_model=GoodsReceiptRead)
async def cancel_goods_receipt(
    grn_id: uuid.UUID,
    reason: Optional[str] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_GRN_CANCEL")),
):
    receipt = await _load_goods_receipt(session, grn_id)
    if receipt.status not in {"DRAFT", "PARTIALLY_RECEIVED"}:
        raise HTTPException(status_code=409, detail="Goods receipt cannot be cancelled in its current state")
    if not reason or not reason.strip():
        raise HTTPException(status_code=422, detail="Cancellation reason is required")
    receipt.status = "CANCELLED"
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="goods_receipt", resource_id=receipt.id, reason=reason.strip(), new_value=_goods_receipt_values(receipt))
    await session.commit()
    return await _load_goods_receipt(session, receipt.id)


def _supplier_values(item: Supplier | None) -> dict | None:
    if item is None:
        return None
    return {
        "supplier_code": item.supplier_code,
        "supplier_name": item.supplier_name,
        "gstin": item.gstin,
        "drug_license_no": item.drug_license_no,
        "address_line1": item.address_line1,
        "address_line2": item.address_line2,
        "city": item.city,
        "state": item.state,
        "postal_code": item.postal_code,
        "country": item.country,
        "contact_person": item.contact_person,
        "phone": item.phone,
        "email": item.email,
        "payment_terms": item.payment_terms,
        "credit_days": item.credit_days,
        "is_active": item.is_active,
        "notes": item.notes,
    }


@router.get("/suppliers", response_model=List[SupplierRead])
async def list_suppliers(
    q: str = Query("", max_length=100),
    include_inactive: bool = False,
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_permission("PHARMACY_SUPPLIER_VIEW")),
):
    stmt = select(Supplier)
    if not include_inactive:
        stmt = stmt.where(Supplier.is_active == True)  # noqa: E712
    term = q.strip()
    if term:
        like = f"%{term}%"
        stmt = stmt.where(or_(Supplier.supplier_code.ilike(like), Supplier.supplier_name.ilike(like)))
    return (await session.execute(stmt.order_by(Supplier.supplier_name).limit(limit))).scalars().all()


@router.get("/suppliers/{supplier_id}", response_model=SupplierRead)
async def get_supplier(
    supplier_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_permission("PHARMACY_SUPPLIER_VIEW")),
):
    item = await session.get(Supplier, supplier_id)
    if not item:
        raise HTTPException(status_code=404, detail="Supplier not found")
    return item


@router.post("/suppliers", response_model=SupplierRead, status_code=201)
async def create_supplier(
    payload: SupplierCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_SUPPLIER_MANAGE")),
):
    code = payload.supplier_code.strip().upper()
    name = payload.supplier_name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Supplier name is required")
    if await session.scalar(select(Supplier).where(Supplier.supplier_code == code)):
        raise HTTPException(status_code=409, detail="Supplier code already exists")
    if payload.credit_days is not None and payload.credit_days < 0:
        raise HTTPException(status_code=422, detail="credit_days cannot be negative")
    item = Supplier(supplier_code=code, supplier_name=name, **payload.model_dump(exclude={"supplier_code", "supplier_name"}))
    session.add(item)
    await session.flush()
    record_audit(session, current_user=current_user, action="CREATE", resource_type="supplier", resource_id=item.id, new_value=_supplier_values(item))
    await session.commit()
    return item


@router.put("/suppliers/{supplier_id}", response_model=SupplierRead)
async def update_supplier(
    supplier_id: uuid.UUID,
    payload: SupplierUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_SUPPLIER_MANAGE")),
):
    item = await session.get(Supplier, supplier_id)
    if not item:
        raise HTTPException(status_code=404, detail="Supplier not found")
    changes = payload.model_dump(exclude_unset=True)
    if "supplier_name" in changes and not (changes["supplier_name"] or "").strip():
        raise HTTPException(status_code=422, detail="Supplier name is required")
    if changes.get("credit_days") is not None and changes["credit_days"] < 0:
        raise HTTPException(status_code=422, detail="credit_days cannot be negative")
    old_value = _supplier_values(item)
    for field, value in changes.items():
        setattr(item, field, value.strip() if isinstance(value, str) and field == "supplier_name" else value)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="supplier", resource_id=item.id, old_value=old_value, new_value=_supplier_values(item))
    await session.commit()
    return item


def _current_tenant_id(current_user: dict) -> uuid.UUID:
    try:
        return uuid.UUID(str(current_user["tenant_id"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(status_code=401, detail="Tenant context is required") from exc


@router.get("/inventory/setup/locations", response_model=List[PharmacyLocationRead])
async def list_setup_locations(
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = _current_tenant_id(current_user)
    return (await session.execute(
        select(PharmacyLocation)
        .where(PharmacyLocation.tenant_id == tenant_id)
        .order_by(PharmacyLocation.location_name)
    )).scalars().all()


async def _default_facility_id(session: AsyncSession) -> uuid.UUID:
    try:
        return await resolve_facility_id(session, None)
    except FacilityError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/inventory/setup/locations", response_model=PharmacyLocationRead, status_code=201)
async def create_setup_location(
    payload: PharmacyLocationCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_role("hospital_admin")),
):
    tenant_id = _current_tenant_id(current_user)
    facility_ids = (await session.execute(
        select(PharmacyLocation.facility_id)
        .where(PharmacyLocation.tenant_id == tenant_id)
        .distinct()
        .limit(2)
    )).scalars().all()
    if len(facility_ids) > 1:
        raise HTTPException(status_code=409, detail="Multiple pharmacy facilities exist; location setup is ambiguous")

    location_code = payload.location_code.upper()
    duplicate = await session.scalar(select(PharmacyLocation.id).where(
        PharmacyLocation.tenant_id == tenant_id,
        PharmacyLocation.location_code == location_code,
    ))
    if duplicate:
        raise HTTPException(status_code=409, detail="Pharmacy location code already exists")

    location = PharmacyLocation(
        tenant_id=tenant_id,
        facility_id=facility_ids[0] if facility_ids else await _default_facility_id(session),
        location_code=location_code,
        location_name=payload.location_name,
        location_type="PHARMACY",
        active=True,
        created_by=uuid.UUID(str(current_user["sub"])),
    )
    session.add(location)
    await session.commit()
    await session.refresh(location)
    return location


@router.get("/inventory/locations", response_model=List[PharmacyLocationRead])
async def list_inventory_locations(
    facility_id: uuid.UUID = Depends(get_facility_id),
    include_inactive: bool = False,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_INVENTORY_VIEW")),
):
    stmt = select(PharmacyLocation).where(
        PharmacyLocation.tenant_id == _current_tenant_id(current_user),
        PharmacyLocation.facility_id == facility_id,
    )
    if not include_inactive:
        stmt = stmt.where(PharmacyLocation.active == True)  # noqa: E712
    return (await session.execute(stmt.order_by(PharmacyLocation.location_name))).scalars().all()


@router.get("/inventory/batches", response_model=List[InventoryBatchRead])
async def list_inventory_batches(
    pharmacy_location_id: uuid.UUID,
    facility_id: uuid.UUID = Depends(get_facility_id),
    medicine_id: Optional[uuid.UUID] = None,
    dispensable_only: bool = True,
    limit: int = Query(100, ge=1, le=500),
    q: Annotated[str | None, Query(max_length=100, description="Part of a medicine name, code or batch number")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_INVENTORY_VIEW")),
):
    tenant_id = _current_tenant_id(current_user)
    if medicine_id is not None:
        return await stock_adjustments.describe_batches(session, await get_fefo_batches_for_medicine(
            session,
            tenant_id=tenant_id,
            facility_id=facility_id,
            pharmacy_location_id=pharmacy_location_id,
            medicine_id=medicine_id,
            as_of_date=await hospital_today(session) if dispensable_only else None,
            limit=limit,
        ))

    stmt = select(InventoryBatch).where(
        InventoryBatch.tenant_id == tenant_id,
        InventoryBatch.facility_id == facility_id,
        InventoryBatch.pharmacy_location_id == pharmacy_location_id,
    )
    if dispensable_only:
        stmt = stmt.where(
            InventoryBatch.status == "ACTIVE",
            InventoryBatch.available_quantity > Decimal("0"),
            InventoryBatch.expiry_date.is_(None) | (InventoryBatch.expiry_date >= await hospital_today(session)),
        )
    if q and q.strip():
        stmt = stmt.where(InventoryBatch.batch_number.ilike(f"%{q.strip()}%") | InventoryBatch.medicine_id.in_(stock_adjustments.matching_medicines(q)))
    stmt = stmt.order_by(InventoryBatch.expiry_date.asc().nulls_last(), InventoryBatch.id).offset((page - 1) * limit).limit(limit)
    return await stock_adjustments.describe_batches(session, (await session.execute(stmt)).scalars().all())


@router.get("/inventory/balance", response_model=InventoryBalanceRead)
async def inventory_balance(
    facility_id: uuid.UUID,
    pharmacy_location_id: uuid.UUID,
    medicine_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_INVENTORY_VIEW")),
):
    return await get_location_medicine_balance(
        session,
        tenant_id=_current_tenant_id(current_user),
        facility_id=facility_id,
        pharmacy_location_id=pharmacy_location_id,
        medicine_id=medicine_id,
    )


@router.get("/inventory/ledger", response_model=List[StockTransactionRead])
async def list_inventory_ledger(
    pharmacy_location_id: uuid.UUID,
    facility_id: uuid.UUID = Depends(get_facility_id),
    medicine_id: Optional[uuid.UUID] = None,
    inventory_batch_id: Optional[uuid.UUID] = None,
    transaction_type: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    page: Annotated[int, Query(ge=1)] = 1,
    day_from: Annotated[date | None, Query(description="First day, in the hospital's time")] = None,
    day_to: Annotated[date | None, Query(description="Last day, in the hospital's time")] = None,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_STOCK_LEDGER_VIEW")),
):
    filters = [
        StockTransaction.tenant_id == _current_tenant_id(current_user),
        StockTransaction.facility_id == facility_id,
        StockTransaction.pharmacy_location_id == pharmacy_location_id,
    ]
    if medicine_id is not None:
        filters.append(StockTransaction.medicine_id == medicine_id)
    if inventory_batch_id is not None:
        filters.append(StockTransaction.inventory_batch_id == inventory_batch_id)
    if transaction_type:
        filters.append(StockTransaction.transaction_type == transaction_type.upper())
    if day_from:
        filters.append(StockTransaction.created_at >= await start_of_day(session, day_from))
    if day_to:
        filters.append(StockTransaction.created_at < await start_of_day(session, day_to + timedelta(days=1)))
    stmt = select(StockTransaction).where(*filters).order_by(StockTransaction.created_at.desc(), StockTransaction.id).offset((page - 1) * limit).limit(limit)
    return await stock_adjustments.describe_ledger(session, (await session.execute(stmt)).scalars().all())


@router.get("/inventory/batches/{inventory_batch_id}/reconciliation", response_model=InventoryReconciliationRead)
async def inventory_batch_reconciliation(
    inventory_batch_id: uuid.UUID,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_INVENTORY_RECONCILE")),
):
    return await reconcile_inventory_batch(
        session,
        inventory_batch_id,
        tenant_id=_current_tenant_id(current_user),
        facility_id=facility_id,
    )


@router.post("/inventory/adjustments", response_model=StockAdjustmentRead, status_code=201)
async def ask_for_stock_adjustment(
    payload: StockAdjustmentCreate,
    facility_id: uuid.UUID = Depends(get_facility_id),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_STOCK_ADJUST_REQUEST")),
):
    """HMS-R056: changes nothing yet. Another person approves it with ``/decision``."""
    try:
        row = await stock_adjustments.ask(session, tenant_id=_current_tenant_id(current_user), facility_id=facility_id,
                                          current_user=current_user, **payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await session.commit()
    return (await stock_adjustments.describe_requests(session, [row]))[0]


@router.get("/inventory/adjustments", response_model=List[StockAdjustmentRead])
async def list_stock_adjustments(
    pharmacy_location_id: uuid.UUID,
    facility_id: uuid.UUID = Depends(get_facility_id),
    waiting: Annotated[bool, Query(description="Only those that wait for a decision")] = False,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 100,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_STOCK_ADJUST_REQUEST")),
):
    """Those that wait first, then the newest."""
    stmt = select(StockAdjustmentRequest).where(
        StockAdjustmentRequest.tenant_id == _current_tenant_id(current_user), StockAdjustmentRequest.facility_id == facility_id,
        StockAdjustmentRequest.pharmacy_location_id == pharmacy_location_id)
    if waiting:
        stmt = stmt.where(StockAdjustmentRequest.status == "PENDING")
    stmt = stmt.order_by((StockAdjustmentRequest.status == "PENDING").desc(), StockAdjustmentRequest.requested_at.desc(), StockAdjustmentRequest.id)
    rows = (await session.execute(stmt.offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return await stock_adjustments.describe_requests(session, rows)


@router.post("/inventory/adjustments/{adjustment_id}/decision", response_model=StockAdjustmentRead)
async def decide_stock_adjustment(
    adjustment_id: uuid.UUID,
    payload: StockAdjustmentDecision,
    facility_id: uuid.UUID = Depends(get_facility_id),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_STOCK_ADJUST")),
):
    try:
        row = await stock_adjustments.decide(session, adjustment_id, tenant_id=_current_tenant_id(current_user), facility_id=facility_id,
                                             approve=payload.approve, note=payload.note, current_user=current_user)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await session.commit()
    return (await stock_adjustments.describe_requests(session, [row]))[0]


@router.post("/inventory/adjustments/{adjustment_id}/withdraw", response_model=StockAdjustmentRead)
async def withdraw_stock_adjustment(
    adjustment_id: uuid.UUID,
    facility_id: uuid.UUID = Depends(get_facility_id),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_STOCK_ADJUST_REQUEST")),
):
    row = await stock_adjustments.withdraw(session, adjustment_id, tenant_id=_current_tenant_id(current_user), facility_id=facility_id,
                                           current_user=current_user)
    await session.commit()
    return (await stock_adjustments.describe_requests(session, [row]))[0]


@router.post("/suppliers/{supplier_id}/deactivate", response_model=SupplierRead)
async def deactivate_supplier(
    supplier_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_SUPPLIER_MANAGE")),
):
    item = await session.get(Supplier, supplier_id)
    if not item:
        raise HTTPException(status_code=404, detail="Supplier not found")
    if item.is_active:
        item.is_active = False
        record_audit(session, current_user=current_user, action="DEACTIVATE", resource_type="supplier", resource_id=item.id, old_value={"is_active": True}, new_value={"is_active": False})
        await session.commit()
    return item


@router.post("/suppliers/import", response_model=List[SupplierRead])
async def import_suppliers(
    items: list[SupplierImportItem],
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_SUPPLIER_MANAGE")),
):
    result = []
    for payload in items:
        code = payload.supplier_code.strip().upper()
        if not payload.supplier_name.strip():
            raise HTTPException(status_code=422, detail="Supplier name is required")
        if payload.credit_days is not None and payload.credit_days < 0:
            raise HTTPException(status_code=422, detail="credit_days cannot be negative")
        item = await session.scalar(select(Supplier).where(Supplier.supplier_code == code))
        old_value = _supplier_values(item)
        values = payload.model_dump(exclude={"supplier_code", "supplier_name"})
        if item:
            item.supplier_name = payload.supplier_name.strip()
            for field, value in values.items():
                setattr(item, field, value)
            item.is_active = True
            action = "UPDATE"
        else:
            item = Supplier(supplier_code=code, supplier_name=payload.supplier_name.strip(), **values)
            session.add(item)
            await session.flush()
            action = "CREATE"
        record_audit(session, current_user=current_user, action=action, resource_type="supplier", resource_id=item.id, old_value=old_value, new_value=_supplier_values(item))
        result.append(item)
    await session.commit()
    return result


@router.get("/medicines/search", response_model=List[FormularyMedicineSearchResult])
async def search_formulary_medicines(
    q: str = Query("", max_length=100),
    department_id: Optional[uuid.UUID] = None,
    prescribable_only: bool = True,
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_role("doctor", "pharmacist", "hospital_admin")),
):
    today = await hospital_today(session)
    stmt = (
        select(HospitalFormulary, MedicineProduct, GenericMedicine, DosageForm, Route)
        .join(MedicineProduct, MedicineProduct.id == HospitalFormulary.medicine_product_id)
        .join(GenericMedicine, GenericMedicine.id == MedicineProduct.generic_medicine_id)
        .join(DosageForm, DosageForm.id == MedicineProduct.dosage_form_id)
        .outerjoin(
            Route,
            and_(
                Route.id == MedicineProduct.default_route_id,
                Route.is_active == True,  # noqa: E712
            ),
        )
        .where(
            HospitalFormulary.is_active == True,  # noqa: E712
            HospitalFormulary.is_approved == True,  # noqa: E712
            MedicineProduct.is_active == True,  # noqa: E712
            GenericMedicine.is_active == True,  # noqa: E712
            DosageForm.is_active == True,  # noqa: E712
            or_(HospitalFormulary.effective_date.is_(None), HospitalFormulary.effective_date <= today),
            or_(HospitalFormulary.expiry_date.is_(None), HospitalFormulary.expiry_date >= today),
        )
    )
    if department_id is not None:
        stmt = stmt.where(HospitalFormulary.department_id == department_id)
    if prescribable_only:
        stmt = stmt.where(HospitalFormulary.is_prescribable == True)  # noqa: E712
    term = q.strip()
    if term:
        like = f"%{term}%"
        stmt = stmt.where(
            or_(
                MedicineProduct.code.ilike(like),
                MedicineProduct.brand_name.ilike(like),
                GenericMedicine.name.ilike(like),
                MedicineProduct.composition.ilike(like),
            )
        )
    rows = (await session.execute(stmt.order_by(MedicineProduct.brand_name, MedicineProduct.code).limit(limit))).all()
    return [
        FormularyMedicineSearchResult(
            medicine_product_id=product.id,
            code=product.code,
            brand_name=product.brand_name,
            generic_name=generic.name,
            strength=product.strength,
            unit=product.unit,
            dosage_form_name=dosage_form.name,
            default_route_name=route.name if route else None,
            composition=product.composition,
            is_controlled_drug=product.is_controlled_drug,
            requires_prescription=product.requires_prescription,
            is_approved=formulary.is_approved,
            is_preferred=formulary.is_preferred,
            is_prescribable=formulary.is_prescribable,
            effective_date=formulary.effective_date,
            expiry_date=formulary.expiry_date,
        )
        for formulary, product, generic, dosage_form, route in rows
    ]


@router.get("", response_model=List[PharmacyQueueRead])
async def list_pharmacy_queue(
    status_filter: Optional[str] = Query(None, alias="status"),
    date_from: worklist.DateFrom = None,
    date_to: worklist.DateTo = None,
    page: worklist.Page = 1,
    page_size: worklist.PageSize = worklist.DEFAULT_PAGE_SIZE,
    response: Response = None,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_permission("PHARMACY_QUEUE_VIEW")),
):
    """One page of pharmacy orders (HMS-R004): changed today, or older and not finished. Dates are the last change."""
    start = await worklist.today_start(session)
    stmt = select(PharmacyQueue).where(*await worklist.scope(
        session, PharmacyQueue.updated_at, start=start, date_from=date_from, date_to=date_to,
        still_open=PharmacyQueue.status.not_in(("dispensed", "cancelled"))))
    if status_filter:
        stmt = stmt.where(PharmacyQueue.status == status_filter)
    rows = await worklist.fetch(session, stmt, order_by=worklist.today_first(PharmacyQueue.updated_at, start),
                                key=PharmacyQueue.id, page=page, page_size=page_size, response=response)
    prescriptions = await worklist.load(session, Prescription, (pq.prescription_id for pq in rows))
    visits = await worklist.load(session, Visit, (rx.visit_id for rx in prescriptions.values()))
    patients = await worklist.load(session, Patient, (visit.patient_id for visit in visits.values()))

    today = await tenant_today(session)
    holds = await _hold_times(session, [pq.id for pq in rows if pq.status == "dispensing"])

    items = []
    for pq in rows:
        item = PharmacyQueueRead.model_validate(pq)
        item.hold_expires_at = holds.get(pq.id)
        rx = prescriptions.get(pq.prescription_id)
        if rx:
            item.visit_id = rx.visit_id
            item.medicines = rx.medicines
            item.has_safety_overrides = any(m.get("safety_override_reason") for m in rx.medicines or [])
            visit = visits.get(rx.visit_id)
            if visit:
                item.patient_id = visit.patient_id
                patient = patients.get(visit.patient_id)
                if patient:
                    item.patient_name = f"{patient.first_name} {patient.last_name}".strip()
                    patient_labels.add_identity(item, patient, today)
        items.append(item)
    return items


async def _hold_times(session: AsyncSession, queue_ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime]:
    """HMS-R015: when the stock held for each order goes back on the shelf."""
    if not queue_ids:
        return {}
    return dict((await session.execute(select(
        PharmacyDispense.pharmacy_queue_id, func.min(PharmacyStockReservation.expires_at),
    ).join(PharmacyStockReservation, PharmacyStockReservation.dispense_id == PharmacyDispense.id).where(
        PharmacyDispense.pharmacy_queue_id.in_(queue_ids), PharmacyStockReservation.status == "ACTIVE",
    ).group_by(PharmacyDispense.pharmacy_queue_id))).tuples().all())


async def _cancel_order(session: AsyncSession, pq: PharmacyQueue, reason: str, current_user: dict) -> str:
    """End whatever stands behind a queue item before it is cancelled. Returns the status it had."""
    dispense = await current_dispense(session, pq, _current_tenant_id(current_user))
    if dispense is not None:
        old_status = pq.status
        await require_permission("PHARMACY_BILLING_CANCEL")(current_user=current_user, session=session)
        try:
            await _cancel_dispense(session, dispense.id, dispense.facility_id, reason, current_user)
        except ValueError as exc:
            await session.rollback()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return old_status
    # The dispense is locked before the queue row everywhere, so the queue row is locked only when there is none.
    # start_pharmacy_dispense takes the same lock: a dispense started meanwhile is seen here.
    await session.refresh(pq, with_for_update=True)
    if pq.status in ("dispensed", "partially_dispensed"):
        raise HTTPException(status_code=409, detail="Medicine has already been dispensed. Use patient return workflow.")
    if await current_dispense(session, pq, _current_tenant_id(current_user)) is not None:
        raise HTTPException(status_code=409, detail="Dispensing has just started on this order. Refresh and try again.")
    return pq.status


@router.patch("/{pq_id}/status", response_model=PharmacyQueueRead)
async def update_pharmacy_status(
    pq_id: uuid.UUID,
    payload: PharmacyStatusUpdate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_QUEUE_STATUS_UPDATE")),
):
    pq = await session.get(PharmacyQueue, pq_id)
    if not pq:
        raise HTTPException(status_code=404, detail="Pharmacy queue item not found")

    allowed_statuses = {"pending", "called", "dispensing", "dispensed", "partially_dispensed", "out_of_stock", "cancelled"}
    if payload.status not in allowed_statuses:
        raise HTTPException(status_code=400, detail=f"Unsupported pharmacy status: {payload.status}")
    if payload.status in ("dispensed", "partially_dispensed"):   # HMS-R006: stock, batch and bill go with it
        raise HTTPException(status_code=409, detail="Medicine is marked as dispensed only by dispensing it. Open the order and dispense it.")

    if payload.status == "cancelled":
        old_status = await _cancel_order(session, pq, (payload.notes or "").strip() or "Pharmacy order cancelled", current_user)
    else:
        await session.refresh(pq, with_for_update=True)
        old_status = pq.status
        if old_status in ("dispensed", "partially_dispensed"):
            raise HTTPException(status_code=409, detail="Medicine has already been dispensed. Use patient return workflow.")
    now = datetime.now(timezone.utc)
    if payload.status != "cancelled" or pq.status != "partially_dispensed":   # cancelling the rest keeps what was given
        pq.status = payload.status
    if payload.status == "called":
        pq.called_at = pq.called_at or now
    elif payload.status == "dispensing":
        pq.dispensing_started_at = pq.dispensing_started_at or now
    if payload.notes is not None:
        pq.notes = payload.notes
    await follow_pharmacy(session, pq, current_user)   # HMS-R007

    rx = await session.get(Prescription, pq.prescription_id)
    visit = await session.get(Visit, rx.visit_id) if rx else None
    record_audit(
        session,
        current_user=current_user,
        action="UPDATE",
        resource_type="pharmacy_dispense",
        resource_id=pq.id,
        patient_id=visit.patient_id if visit else None,
        visit_id=rx.visit_id if rx else None,
        old_value={"status": old_status},
        new_value={"status": pq.status, "notes": pq.notes},
    )

    await session.commit()
    await session.refresh(pq)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "pharmacy:update", {
        "event": "pharmacy_status_updated",
        "pq_id": str(pq.id),
        "status": pq.status,
    })

    item = PharmacyQueueRead.model_validate(pq)
    rx = await session.get(Prescription, pq.prescription_id)
    if rx:
        item.visit_id = rx.visit_id
        item.medicines = rx.medicines
        item.has_safety_overrides = any(m.get("safety_override_reason") for m in rx.medicines or [])
        visit = await session.get(Visit, rx.visit_id)
        if visit:
            item.patient_id = visit.patient_id
            patient = await session.get(Patient, visit.patient_id)
            if patient:
                item.patient_name = f"{patient.first_name} {patient.last_name}".strip()
                patient_labels.add_identity(item, patient, await tenant_today(session))
    return item


@router.get("/{pq_id}/dispense", response_model=PharmacyCurrentDispense)
async def current_pharmacy_dispense(
    pq_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_START")),
):
    """The dispense in progress on a queue item and its bill; both null when nobody has started it."""
    queue = await session.get(PharmacyQueue, pq_id)
    if queue is None:
        raise HTTPException(status_code=404, detail="Pharmacy queue item not found")
    dispense = await current_dispense(session, queue, _current_tenant_id(current_user))
    invoice = await session.get(Invoice, dispense.invoice_id) if dispense is not None and dispense.invoice_id else None
    return PharmacyCurrentDispense.model_validate({
        "dispense": dispense, "invoice": invoice, "hold_expires_at": (await _hold_times(session, [pq_id])).get(pq_id)}, from_attributes=True)


@router.post("/{pq_id}/start", response_model=PharmacyQueueRead)
async def start_pharmacy_queue_item(
    pq_id: uuid.UUID,
    payload: PharmacyDispenseStart,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_START")),
):
    try:
        dispense = await start_pharmacy_dispense(
            session,
            queue_id=pq_id,
            tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=payload.facility_id,
            pharmacy_location_id=payload.pharmacy_location_id,
            started_by=uuid.UUID(str(current_user["sub"])),
        )
        record_audit(
            session,
            current_user=current_user,
            action="START",
            resource_type="pharmacy_dispense",
            resource_id=dispense.id,
            patient_id=dispense.patient_id,
            visit_id=dispense.visit_id,
            new_value={"status": dispense.status, "pharmacy_queue_id": str(pq_id)},
        )
        await session.commit()
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    queue = await session.get(PharmacyQueue, pq_id)
    result = PharmacyQueueRead.model_validate(queue)
    result.dispense_id = dispense.id
    return result


@router.post("/dispenses/{dispense_id}/validate", response_model=PharmacyDispenseRead)
async def validate_pharmacy_dispense_route(
    dispense_id: uuid.UUID,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_VALIDATE")),
):
    try:
        dispense = await validate_pharmacy_dispense(
            session,
            dispense_id=dispense_id,
            tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id,
            validated_by=uuid.UUID(str(current_user["sub"])),
        )
        record_audit(
            session,
            current_user=current_user,
            action="VALIDATE",
            resource_type="pharmacy_dispense",
            resource_id=dispense.id,
            patient_id=dispense.patient_id,
            visit_id=dispense.visit_id,
            new_value={"status": dispense.status, "prescription_version": dispense.prescription_version},
        )
        await session.commit()
        return dispense
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/dispenses/{dispense_id}/outside-purchase", response_model=PharmacyDispenseRead)
async def record_outside_purchase(
    dispense_id: uuid.UUID,
    payload: OutsidePurchaseCreate,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_OUTSIDE_PURCHASE")),
):
    try:
        dispense = await confirm_outside_purchase_fulfillment(
            session,
            dispense_id=dispense_id,
            tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id,
            quantities={item.dispense_item_id: item.quantity for item in payload.items},
            confirmed_by=uuid.UUID(str(current_user["sub"])),
        )
        record_audit(
            session,
            current_user=current_user,
            action="OUTSIDE_PURCHASE",
            resource_type="pharmacy_dispense",
            resource_id=dispense.id,
            patient_id=dispense.patient_id,
            visit_id=dispense.visit_id,
            new_value={"status": dispense.status, "fulfillment_mode": dispense.fulfillment_mode},
        )
        await session.commit()
        return dispense
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/dispenses/{dispense_id}/substitution", response_model=PharmacyDispenseRead)
async def approve_substitution(
    dispense_id: uuid.UUID,
    payload: PharmacySubstitutionCreate,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_SUBSTITUTE")),
):
    try:
        item = await approve_pharmacy_substitution(
            session,
            dispense_id=dispense_id,
            dispense_item_id=payload.dispense_item_id,
            tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id,
            dispensed_medicine_product_id=payload.dispensed_medicine_product_id,
            substitution_reason=payload.substitution_reason,
            approved_by=uuid.UUID(str(current_user["sub"])),
        )
        dispense = await session.get(PharmacyDispense, dispense_id)
        record_audit(
            session,
            current_user=current_user,
            action="SUBSTITUTION_APPROVED",
            resource_type="pharmacy_dispense_item",
            resource_id=item.id,
            patient_id=dispense.patient_id if dispense else None,
            visit_id=dispense.visit_id if dispense else None,
            new_value={"dispensed_medicine_product_id": str(item.dispensed_medicine_product_id), "reason": item.substitution_reason},
        )
        await session.commit()
        return dispense
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/dispenses/{dispense_id}/confirm", response_model=PharmacyDispenseRead)
async def confirm_pharmacy_dispense(
    dispense_id: uuid.UUID,
    payload: PharmacyDispenseConfirm,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_CONFIRM")),
):
    try:
        dispense = await confirm_dispense_stock_consumption(
            session,
            dispense_id=dispense_id,
            tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id,
            confirmed_by=uuid.UUID(str(current_user["sub"])),
            billing_authorized=payload.billing_authorized,
        )
        record_audit(
            session,
            current_user=current_user,
            action="CONFIRM",
            resource_type="pharmacy_dispense",
            resource_id=dispense.id,
            patient_id=dispense.patient_id,
            visit_id=dispense.visit_id,
            new_value={"status": dispense.status, "billing_authorized": payload.billing_authorized},
        )
        await session.commit()
        return dispense
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/dispenses/{dispense_id}/items", response_model=List[PharmacyDispenseItemRead])
async def list_pharmacy_dispense_items(
    dispense_id: uuid.UUID,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    _: dict = Depends(require_permission("PHARMACY_BILLING_VIEW")),
):
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == uuid.UUID(str(_["tenant_id"])),
        PharmacyDispense.facility_id == facility_id,
    ))
    if dispense is None:
        raise HTTPException(status_code=404, detail="Pharmacy dispense not found")
    return await dispense_lines(session, dispense, await tenant_today(session))


@router.post("/dispenses/{dispense_id}/prepare", response_model=PharmacyDispenseRead)
async def prepare_dispense_supply(
    dispense_id: uuid.UUID,
    payload: PharmacySupplyPlan,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_FULFILL")),
):
    """HMS-R013: hold the stock to give, record what is bought outside, and make the order ready for billing. One
    transaction. What is neither given nor bought outside stays owed and can be given later."""
    needed = ["PHARMACY_DISPENSE_ALLOCATE", "PHARMACY_STOCK_RESERVE"]
    if any(line.outside for line in payload.lines):
        needed.append("PHARMACY_DISPENSE_OUTSIDE_PURCHASE")
    for permission in needed:
        await require_permission(permission)(current_user=current_user, session=session)
    plan = {line.dispense_item_id: LinePlan(give=line.give, outside=line.outside) for line in payload.lines}
    if len(plan) != len(payload.lines):
        raise HTTPException(status_code=422, detail="A medicine appears twice in the request")
    try:
        dispense = await prepare_supply(
            session, dispense_id=dispense_id, tenant_id=_current_tenant_id(current_user), facility_id=facility_id,
            plan=plan, user_id=uuid.UUID(str(current_user["sub"])), today=await tenant_today(session))
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit(session, current_user=current_user, action="PREPARE", resource_type="pharmacy_dispense",
                 resource_id=dispense.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id,
                 new_value={"status": dispense.status, "fulfillment_mode": dispense.fulfillment_mode, "lines": [
                     {"dispense_item_id": str(item_id), "give": str(line.give), "outside": str(line.outside)}
                     for item_id, line in plan.items()]})
    await session.commit()
    return dispense


async def _cancel_refund_shift(session: AsyncSession, dispense_id: uuid.UUID, current_user: dict):
    """A-50: cancelling a paid dispense hands the money back; at the counter that needs an open cash shift."""
    row = (await session.execute(select(Invoice, PharmacyDispense.billing_status).join(
        PharmacyDispense, PharmacyDispense.invoice_id == Invoice.id).where(PharmacyDispense.id == dispense_id))).first()
    if row is None or row[0].status != "paid" or row[1] != "AUTHORIZED":
        return None
    if not (await refund_channel(session, row[0])).at_counter:
        return None
    try:
        return await require_open_shift(session, current_user)
    except ShiftError as exc:
        raise HTTPException(status_code=exc.status_code, detail="Open a cash shift before refunding at the counter") from exc


async def _cancel_dispense(session: AsyncSession, dispense_id: uuid.UUID, facility_id: uuid.UUID, reason: str,
                           current_user: dict) -> PharmacyDispense:
    """Cancel a dispense: held stock is released, a paid bill is refunded and an unpaid one cancelled.
    Raises ValueError when it cannot be cancelled; the caller rolls back or commits."""
    user_id, tenant_id = uuid.UUID(str(current_user["sub"])), _current_tenant_id(current_user)
    scope = (PharmacyDispense.id == dispense_id, PharmacyDispense.tenant_id == tenant_id,
             PharmacyDispense.facility_id == facility_id)
    # Lock the bill first, then the dispense, as a payment does, and re-read both: a payment racing the
    # cancellation is either refunded here or refused because the bill is cancelled.
    invoice_id = await session.scalar(select(PharmacyDispense.invoice_id).where(*scope))
    invoice = None
    if invoice_id is not None:
        invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update()
                                       .execution_options(populate_existing=True))
    locked = await session.scalar(select(PharmacyDispense).where(*scope).with_for_update()
                                  .execution_options(populate_existing=True))
    if locked is not None and locked.invoice_id != invoice_id:
        raise ValueError("This order was billed just now. Refresh and try again.")
    refund_shift = await _cancel_refund_shift(session, dispense_id, current_user)
    dispense = await release_dispense_reservations(
        session,
        dispense_id=dispense_id,
        tenant_id=tenant_id,
        facility_id=facility_id,
        released_by=user_id,
        reason=reason,
        current_user=current_user,
        refund_shift=refund_shift,
    )
    if invoice is not None and invoice.status not in ("paid", "refunded", "cancelled"):
        old_invoice_status = invoice.status
        mark_cancelled(invoice, cancelled_by=user_id, approved_by=user_id, reason=reason)
        record_audit(session, current_user=current_user, action="PHARMACY_BILLING_CANCELLED", resource_type="invoice", resource_id=invoice.id, visit_id=invoice.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(dispense.id), "old_status": old_invoice_status, "new_status": "cancelled", "reason": reason})
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="pharmacy_dispense", resource_id=dispense.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"status": dispense.status, "reason": reason})
    return dispense


@router.post("/dispenses/{dispense_id}/cancel", response_model=PharmacyDispenseRead)
async def cancel_pharmacy_dispense(
    dispense_id: uuid.UUID,
    payload: PharmacyReservationRelease,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_BILLING_CANCEL")),
):
    try:
        dispense = await _cancel_dispense(session, dispense_id, facility_id, payload.reason, current_user)
        await session.commit()
        return dispense
    except BillingControlError as exc:
        await session.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/dispenses/{dispense_id}/allocation-proposal", response_model=PharmacyDispenseRead)
async def propose_dispense_allocation(
    dispense_id: uuid.UUID,
    payload: PharmacyAllocationRequest,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_ALLOCATE")),
):
    try:
        dispense = await propose_pharmacy_allocations(
            session, dispense_id=dispense_id, tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id, proposed_by=uuid.UUID(str(current_user["sub"])),
            requested_quantities=payload.requested_quantities,
        )
        record_audit(session, current_user=current_user, action="ALLOCATE", resource_type="pharmacy_dispense", resource_id=dispense.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"status": dispense.status})
        await session.commit()
        return dispense
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/dispenses/{dispense_id}/reserve", response_model=List[PharmacyReservationRead])
async def reserve_dispense_stock(
    dispense_id: uuid.UUID,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_STOCK_RESERVE")),
):
    try:
        reservations = await create_stock_reservations(
            session, dispense_id=dispense_id, tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id, reserved_by=uuid.UUID(str(current_user["sub"])),
        )
        dispense = await session.get(PharmacyDispense, dispense_id)
        record_audit(session, current_user=current_user, action="RESERVE", resource_type="pharmacy_dispense", resource_id=dispense_id, patient_id=dispense.patient_id if dispense else None, visit_id=dispense.visit_id if dispense else None, new_value={"reservation_count": len(reservations)})
        await session.commit()
        return reservations
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/reservations/{reservation_id}/release", response_model=PharmacyReservationRead)
async def release_dispense_reservation(
    reservation_id: uuid.UUID,
    payload: PharmacyReservationRelease,
    facility_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_STOCK_RESERVATION_RELEASE")),
):
    try:
        reservation = await release_stock_reservation(
            session, reservation_id=reservation_id, tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id, released_by=uuid.UUID(str(current_user["sub"])), reason=payload.reason,
        )
        record_audit(session, current_user=current_user, action="RESERVATION_RELEASE", resource_type="pharmacy_stock_reservation", resource_id=reservation.id, new_value={"status": reservation.status, "reason": reservation.release_reason})
        await session.commit()
        return reservation
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/dispenses/{dispense_id}/fulfill-internally", response_model=PharmacyDispenseRead)
async def fulfill_dispense_internally(
    dispense_id: uuid.UUID,
    partial: bool = False,
    facility_id: uuid.UUID = Query(...),
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_DISPENSE_FULFILL")),
):
    try:
        service = confirm_partial_internal_fulfillment if partial else confirm_full_internal_fulfillment
        dispense = await service(
            session, dispense_id=dispense_id, tenant_id=uuid.UUID(str(current_user["tenant_id"])),
            facility_id=facility_id, confirmed_by=uuid.UUID(str(current_user["sub"])),
        )
        record_audit(session, current_user=current_user, action="FULFILL", resource_type="pharmacy_dispense", resource_id=dispense.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"status": dispense.status, "fulfillment_mode": dispense.fulfillment_mode})
        await session.commit()
        return dispense
    except (KeyError, ValueError) as exc:
        await session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# ── Patient notification ──────────────────────────────────────────────────────

async def _queue_prescription_ready(session: AsyncSession, rx: Optional[Prescription], current_user: dict) -> None:
    """Queue the 'prescription ready' message in the caller's transaction (A-05).

    The worker builds the in-house PDF from the OPD prescription snapshot and
    sends the patient a signed, expiring link via MSG91 (WhatsApp, SMS fallback).
    """
    if rx is None or rx.status != "finalized":
        return
    visit = await session.get(Visit, rx.visit_id)
    patient = await session.get(Patient, visit.patient_id) if visit else None
    if not patient or not patient.phone:
        return
    doctor = await session.get(Doctor, visit.doctor_id) if visit.doctor_id else None
    hospital_name, _ = await hospital_context(session, current_user.get("tenant_schema"))
    send_notification(session, patient, TemplateKey.PRESCRIPTION_READY, {
        "patient_name": patient.first_name,
        "hospital_name": hospital_name,
        "doctor_name": doctor.full_name if doctor else "",
    }, attachment={"type": "prescription", "prescription_id": str(rx.id)})


# ── Bill endpoint ─────────────────────────────────────────────────────────────

@router.post("/{pq_id}/bill", response_model=InvoiceRead, status_code=status.HTTP_201_CREATED)
async def bill_pharmacy_dispense(
    pq_id: uuid.UUID,
    payload: PharmacyBillCreate,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_BILLING_CREATE")),
):
    """
    Create an invoice for pharmacy dispense and optionally trigger Razorpay order.
    - payment_method=cash   → marks invoice paid immediately, advances queue to dispensed,
                              sends prescription PDF via WhatsApp to patient
    - payment_method=online → creates Razorpay order, returns razorpay_order_id for frontend checkout
    """
    logger.info(
        "Pharmacy bill: Start - pq_id=%s, payment_method=%s, discount=%.2f",
        pq_id, payload.payment_method, payload.discount,
    )

    tenant_id = uuid.UUID(str(current_user["tenant_id"]))
    # An order can have more than one dispense: an expired one, or an earlier part. The latest live one is billed.
    dispense = await session.scalar(
        select(PharmacyDispense).where(
            PharmacyDispense.pharmacy_queue_id == pq_id,
            PharmacyDispense.tenant_id == tenant_id,
            PharmacyDispense.status.not_in(("CANCELLED", "EXPIRED")),
        ).order_by(PharmacyDispense.created_at.desc()).limit(1).with_for_update()
    )
    if dispense is not None and dispense.invoice_id is not None:
        existing_invoice = await session.get(Invoice, dispense.invoice_id)
        if existing_invoice is not None:
            record_audit(session, current_user=current_user, action="PHARMACY_INVOICE_REUSED", resource_type="invoice", resource_id=existing_invoice.id, new_value={"invoice_id": str(existing_invoice.id), "pharmacy_dispense_id": str(dispense.id), "reason": "idempotent retry"})
            await session.commit()
            return existing_invoice
    
    pq = await session.get(PharmacyQueue, pq_id)
    if not pq:
        raise HTTPException(status_code=404, detail="Pharmacy queue item not found")
    allowed_billable_statuses = {"pending", "called", "dispensing"}
    if pq.status not in allowed_billable_statuses:
        raise HTTPException(status_code=400, detail=f"Queue item is not billable in status {pq.status}")

    if dispense is None:
        raise HTTPException(status_code=400, detail="Pharmacy dispense is required before billing")
    if dispense.status not in {"READY_FOR_BILLING", "PARTIALLY_FULFILLED"}:
        raise HTTPException(status_code=400, detail=f"Pharmacy dispense is not ready for billing in status {dispense.status}")

    # A-50: an online bill needs the hospital's Razorpay connection; check before any invoice exists.
    if payload.payment_method == "online":
        await ensure_feature_enabled("razorpay", current_user, session)
        account = await department_account(session, current_user.get("tenant_schema"), PHARMACY)     # HMS-R044
        if await tenant_razorpay_keys(session, current_user.get("tenant_schema"), account) is None:
            raise HTTPException(status_code=409, detail=_PAYMENTS_NOT_CONFIGURED)

    rx = await session.get(Prescription, pq.prescription_id)
    if not rx:
        raise HTTPException(status_code=404, detail="Prescription not found")
    visit = await session.get(Visit, rx.visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    patient = await session.get(Patient, visit.patient_id) if visit else None

    dispense_items = list((await session.execute(
        select(PharmacyDispenseItem).where(PharmacyDispenseItem.dispense_id == dispense.id)
        .order_by(PharmacyDispenseItem.created_at, PharmacyDispenseItem.id)
    )).scalars().all())
    try:
        li_dicts = await resolve_billable_pharmacy_line_items(
            session,
            dispense_items=dispense_items,
            tenant_id=tenant_id,
            facility_id=dispense.facility_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    requested_total_quantity = sum(Decimal(str(li["qty"])) for li in li_dicts)
    if payload.discount != 0:
        raise HTTPException(status_code=400, detail="Pharmacy discounts require an approved server-side billing policy")

    try:
        await validate_billable_dispense_quantities(
            session,
            dispense_id=dispense.id,
            tenant_id=tenant_id,
            facility_id=dispense.facility_id,
            requested_total_quantity=requested_total_quantity,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # A-14: lines with GST breakup. MRP is tax-inclusive: the patient pays qty × MRP and the GST is carved out.
    invoice = Invoice(
        id=uuid.uuid4(),
        visit_id=rx.visit_id,
        uhid=patient.uhid if patient else None,
        line_items=[],
        subtotal=Decimal("0"),
        discount=Decimal("0"),
        tax=Decimal("0"),
        total=Decimal("0"),
        paid_amount=Decimal("0"),
        source="pharmacy_dispense" if dispense else "pharmacy",
        pharmacy_queue_id=pq_id,
        pharmacy_dispense_id=dispense.id,
        status="draft",
    )
    dispense.invoice_id = invoice.id
    session.add(invoice)
    await session.flush()
    await add_lines(session, invoice, await pharmacy_line_inputs(session, li_dicts, dispense_items))
    total = Decimal(str(invoice.total))
    record_audit(session, current_user=current_user, action="PHARMACY_INVOICE_CREATED", resource_type="invoice", resource_id=invoice.id, patient_id=visit.patient_id, visit_id=visit.id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(dispense.id), "queue_id": str(pq_id), "total": float(total), "line_count": len(li_dicts)})

    tenant = current_user.get("tenant_schema", "public")
    
    logger.info(
        "Pharmacy bill: Created invoice %s - payment_method=%s, total=%.2f, tenant=%s",
        invoice.id, payload.payment_method, total, tenant,
    )

    if payload.payment_method == "cash":
        logger.info("Pharmacy bill: Processing CASH payment for invoice %s", invoice.id)
        
        # A-16: recorded as a payment in the pharmacist's open cash shift
        try:
            shift = await require_open_shift(session, current_user)
        except ShiftError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        await apply_payment(session, invoice, amount=total, payment_method="cash", shift=shift)
        record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_INITIATED", resource_type="invoice", resource_id=invoice.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(dispense.id), "payment_method": "cash", "amount": float(invoice.total)})
        record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_COMPLETED", resource_type="invoice", resource_id=invoice.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(dispense.id), "payment_method": "cash", "amount": float(invoice.total)})
        
        logger.info(
            "Pharmacy bill: Set invoice to paid - status=%s, payment_method=%s, paid_at=%s",
            invoice.status, invoice.payment_method, invoice.paid_at,
        )
        try:
            authorized = await authorize_pharmacy_billing(
                session,
                dispense_id=dispense.id,
                tenant_id=tenant_id,
                facility_id=dispense.facility_id,
                confirmed_by=uuid.UUID(str(current_user["sub"])),
                invoice_id=invoice.id,
            )
            record_audit(session, current_user=current_user, action="PHARMACY_DISPENSE_AUTHORIZED", resource_type="pharmacy_dispense", resource_id=authorized.id, patient_id=authorized.patient_id, visit_id=authorized.visit_id, new_value={"invoice_id": str(invoice.id), "billing_status": authorized.billing_status, "status": authorized.status})
            confirmed = await confirm_dispense_stock_consumption(
                session,
                dispense_id=authorized.id,
                tenant_id=tenant_id,
                facility_id=authorized.facility_id,
                confirmed_by=uuid.UUID(str(current_user["sub"])),
                billing_authorized=True,
            )
            record_audit(session, current_user=current_user, action="PHARMACY_DISPENSE_CONFIRMED", resource_type="pharmacy_dispense", resource_id=confirmed.id, patient_id=confirmed.patient_id, visit_id=confirmed.visit_id, new_value={"invoice_id": str(invoice.id), "billing_status": confirmed.billing_status, "status": confirmed.status})
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        if not await given_before(session, dispense):      # the patient already has it from the first part
            await _queue_prescription_ready(session, rx, current_user)
        await session.commit()
        await session.refresh(invoice)
        await ws_manager.broadcast(tenant, "pharmacy:update", {
            "event": "pharmacy_status_updated",
            "pq_id": str(pq_id),
            "status": pq.status,
        })

    else:
        # online — create Razorpay order and broadcast payment request to POS kiosk
        await ensure_feature_enabled("razorpay", current_user, session)
        logger.info("Pharmacy bill: Processing ONLINE payment for invoice %s", invoice.id)
        record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_INITIATED", resource_type="invoice", resource_id=invoice.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(dispense.id), "payment_method": "online", "amount": float(invoice.total)})
        
        await session.commit()
        await session.refresh(invoice)
        logger.info("Pharmacy bill: Committed invoice to DB, now creating Razorpay order")
        
        account = await account_for(session, tenant, invoice)
        rz_keys = await tenant_razorpay_keys(session, tenant, account)
        rz_order = await asyncio.to_thread(
            create_razorpay_order,
            amount_rupees=float(total),
            receipt=str(invoice.id)[:40],
            key_id=rz_keys.key_id if rz_keys else None,
            key_secret=rz_keys.key_secret if rz_keys else None,
            notes={"tenant_schema": tenant, "source": "pharmacy", "invoice_id": str(invoice.id)},
        )
        logger.info("Pharmacy bill: Razorpay order created: %s", rz_order)
        
        if rz_order:
            invoice.razorpay_order_id, invoice.payment_account = rz_order["id"], account
            logger.info("Pharmacy bill: Set razorpay_order_id=%s on invoice", rz_order["id"])
            
            await session.commit()
            logger.info("Pharmacy bill: Committed razorpay_order_id to DB")
            
            await session.refresh(invoice)
            logger.info(
                "Pharmacy bill: Refreshed invoice - razorpay_order_id=%s, status=%s",
                invoice.razorpay_order_id, invoice.status,
            )

            # Validate Razorpay is configured before broadcasting
            if rz_keys is None:
                logger.error("Razorpay online payment requested but no Razorpay connection is configured for tenant %s", tenant)
                raise HTTPException(
                    status_code=500, 
                    detail="Razorpay payment gateway is not configured. Contact administrator."
                )

            # Broadcast payment request to POS screen (kiosk)
            broadcast_payload = {
                "event": "payment_request",
                "razorpay_key_id": rz_keys.key_id,
                "razorpay_order_id": rz_order["id"],
                "invoice_id": str(invoice.id),
                "amount": int(float(total) * 100),  # paise
                "amount_display": f"₹{float(total):.0f}",
                "patient_name": f"{patient.first_name} {patient.last_name}".strip() if patient else "Patient",
                "uhid": patient.uhid if patient else "",
                "description": f"Pharmacy Dispense — {patient.first_name} {patient.last_name}".strip() if patient else "Patient",
            }
            
            # Log exactly what's being broadcast
            logger.info(
                "Pharmacy bill: Broadcasting payload - %s",
                json.dumps({
                    "event": broadcast_payload.get("event"),
                    "razorpay_key_id": broadcast_payload.get("razorpay_key_id"),
                    "razorpay_order_id": broadcast_payload.get("razorpay_order_id"),
                    "invoice_id": broadcast_payload.get("invoice_id"),
                    "tenant": tenant,
                })
            )
            
            await ws_manager.broadcast(tenant, "pos:payment", broadcast_payload)
            logger.info("Pharmacy bill: Broadcasted payment_request to POS")
        else:
            logger.error("Pharmacy bill: Failed to create Razorpay order for invoice %s", invoice.id)

    logger.info(
        "Pharmacy bill: Returning invoice %s - status=%s, razorpay_order_id=%s, payment_method=%s",
        invoice.id, invoice.status, invoice.razorpay_order_id, invoice.payment_method,
    )
    return invoice


async def _dispense_paid_order(session: AsyncSession, invoice: Invoice, current_user: dict) -> PharmacyDispense:
    """Take the stock of a paid order and mark it dispensed (HMS-R006). Before, only the order's status changed."""
    dispense = await session.get(PharmacyDispense, invoice.pharmacy_dispense_id) if invoice.pharmacy_dispense_id else None
    if dispense is None:
        raise HTTPException(status_code=409, detail="This bill has no dispensing behind it. Open the order and dispense it.")
    scope = dict(dispense_id=dispense.id, tenant_id=dispense.tenant_id, facility_id=dispense.facility_id,
                 confirmed_by=uuid.UUID(str(current_user["sub"])))
    try:
        await authorize_pharmacy_billing(session, invoice_id=invoice.id, **scope)
        dispense = await confirm_dispense_stock_consumption(session, billing_authorized=True, **scope)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    record_audit(session, current_user=current_user, action="PHARMACY_DISPENSE_CONFIRMED", resource_type="pharmacy_dispense", resource_id=dispense.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"invoice_id": str(invoice.id), "billing_status": dispense.billing_status, "status": dispense.status})
    return dispense


@router.patch("/{pq_id}/verify-payment", response_model=dict)
async def verify_pharmacy_payment(
    pq_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user: dict = Depends(require_permission("PHARMACY_BILLING_VERIFY")),
):
    """
    Verify if Razorpay payment was captured for a pharmacy dispense.
    Used as fallback when webhook misses or modal needs to confirm payment status.
    
    Returns:
    - {success: true, status: "dispensed"} if payment captured and the medicine dispensed from stock
    - {success: false, status: "pending", reason: "..."} if payment not yet captured
    """
    pq = await session.get(PharmacyQueue, pq_id)
    if not pq:
        raise HTTPException(status_code=404, detail="Pharmacy queue item not found")

    # Find the invoice for this pharmacy queue
    invoice = (await session.execute(
        select(Invoice).where(Invoice.pharmacy_queue_id == pq_id)
        .order_by(Invoice.status.in_(("cancelled", "refunded")), Invoice.created_at.desc()).limit(1)
        .with_for_update()  # A-50: one payment at a time
    )).scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found for this pharmacy order")
    record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_VERIFICATION_ATTEMPTED", resource_type="invoice", resource_id=invoice.id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(invoice.pharmacy_dispense_id), "queue_id": str(pq_id)})

    # If already dispensed, no need to verify
    if pq.status == "dispensed":
        return {"success": True, "status": "dispensed"}

    # Already paid, for example by the webhook: only the dispensing is left to finish.
    if invoice.status == "paid":
        await _dispense_paid_order(session, invoice, current_user)
        await session.commit()
        await session.refresh(pq)
        return {"success": True, "status": pq.status}

    # Check if Razorpay order exists and has payment
    if not invoice.razorpay_order_id:
        record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_VERIFICATION_FAILED", resource_type="invoice", resource_id=invoice.id, new_value={"invoice_id": str(invoice.id), "reason": "No Razorpay order created"})
        await session.commit()
        return {"success": False, "status": "pending", "reason": "No Razorpay order created"}

    rz_keys = await tenant_razorpay_keys(session, current_user.get("tenant_schema"), invoice.payment_account or HOSPITAL)
    payment = await asyncio.to_thread(
        fetch_order_payments, order_id=invoice.razorpay_order_id, key_id=rz_keys.key_id, key_secret=rz_keys.key_secret,
    ) if rz_keys else None
    if not payment:
        record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_VERIFICATION_FAILED", resource_type="invoice", resource_id=invoice.id, new_value={"invoice_id": str(invoice.id), "reason": "No captured payment found"})
        await session.commit()
        return {"success": False, "status": "pending", "reason": "No captured payment found on Razorpay"}

    # Payment captured: record it, then dispense.
    # A-14: recorded as a payment so the invoice's paid amount and balance are right.
    try:
        recorded = await apply_payment(session, invoice, amount=invoice.balance,
                                       payment_method=str(payment.get("method") or "razorpay"),
                                       transaction_reference=payment.get("id"), gateway="razorpay")
    except PaymentRejected as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if recorded is not None:
        invoice.razorpay_payment_id = payment.get("id")
    # The money is with the hospital: it stays recorded even when the stock cannot be taken just now.
    await session.commit()
    dispense = await _dispense_paid_order(session, invoice, current_user)
    record_audit(session, current_user=current_user, action="PHARMACY_PAYMENT_VERIFICATION_SUCCEEDED", resource_type="invoice", resource_id=invoice.id, patient_id=dispense.patient_id, visit_id=dispense.visit_id, new_value={"invoice_id": str(invoice.id), "dispense_id": str(dispense.id), "payment_id": invoice.razorpay_payment_id})

    # Pharmacy queue is treated as a domain-specific workflow, not a visit-state mutation.
    rx = await session.get(Prescription, pq.prescription_id)
    if not await given_before(session, dispense):
        await _queue_prescription_ready(session, rx, current_user)

    await session.commit()
    await session.refresh(invoice)
    await session.refresh(pq)

    tenant = current_user.get("tenant_schema", "public")
    await ws_manager.broadcast(tenant, "pharmacy:update", {
        "event": "pharmacy_status_updated",
        "pq_id": str(pq_id),
        "status": pq.status,
    })

    return {"success": True, "status": pq.status}