from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.tenant.inventory_batch import InventoryBatch
from app.services.hospital_day import hospital_today
from app.services.stock_ledger_service import assert_inventory_batch_not_frozen
from app.models.tenant.invoice import CLOSED_INVOICE_STATUSES, Invoice
from app.services.audit_service import record_audit
from app.services.billing_controls import issue_credit_note, mark_cancelled, refund_channel
from app.services.patient_routing import follow_pharmacy
from app.services.worklist import as_utc
from app.models.tenant.pharmacy_dispense import PharmacyDispense, PharmacyDispenseAllocation, PharmacyDispenseItem, PharmacyStockReservation
from app.models.tenant.stock_transaction import StockTransaction
from app.models.tenant.pharmacy_location import PharmacyLocation
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.prescription import Prescription, PrescriptionItem
from app.models.tenant.visit import Visit
from app.models.tenant.hospital_formulary import HospitalFormulary
from app.models.tenant.manufacturer import Manufacturer
from app.models.tenant.medicine_product import MedicineProduct


def _decimal_quantity(value: Any) -> Decimal:
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Prescription quantity is invalid") from exc
    if quantity <= 0:
        raise ValueError("Prescription quantity must be positive")
    return quantity


HOLD_EXPIRED = "Stock hold time passed"

# A dispense that is over. A later one can still give the rest of a part-given order (HMS-R013).
FINISHED_DISPENSES = ("CONFIRMED", "OUTSIDE_FULFILLED")
DEAD_DISPENSES = ("CANCELLED", "EXPIRED")


def given_product_id(item: PharmacyDispenseItem) -> uuid.UUID | None:
    """The product that leaves the shelf: the approved substitute, or what was prescribed."""
    return item.dispensed_medicine_product_id or item.prescribed_medicine_product_id


def outstanding(item: PharmacyDispenseItem) -> Decimal:
    return item.prescribed_quantity - (item.internal_confirmed_quantity or 0) - (item.outside_purchase_quantity or 0)


async def current_dispense(session: AsyncSession, queue: PharmacyQueue, tenant_id: uuid.UUID) -> PharmacyDispense | None:
    """The dispense an order stands on: the one in progress, else the finished one. None when nobody has started, or
    when part was given and the rest can be started."""
    dispenses = (await session.scalars(select(PharmacyDispense).where(
        PharmacyDispense.pharmacy_queue_id == queue.id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.status.not_in(DEAD_DISPENSES),
    ).order_by(PharmacyDispense.created_at.desc()))).all()
    for dispense in dispenses:
        if dispense.status not in FINISHED_DISPENSES:
            return dispense
    return dispenses[0] if dispenses and queue.status != "partially_dispensed" else None


async def given_before(session: AsyncSession, dispense: PharmacyDispense) -> bool:
    """Whether an earlier dispense of the same order was finished."""
    if dispense.pharmacy_queue_id is None:
        return False
    return await session.scalar(select(PharmacyDispense.id).where(
        PharmacyDispense.pharmacy_queue_id == dispense.pharmacy_queue_id, PharmacyDispense.id != dispense.id,
        PharmacyDispense.status.in_(FINISHED_DISPENSES)).limit(1)) is not None


async def _supplied_before(session: AsyncSession, dispense: PharmacyDispense) -> dict[uuid.UUID, Decimal]:
    """Quantity per prescription item that earlier dispenses of this order gave out or sent to an outside shop."""
    if dispense.pharmacy_queue_id is None:
        return {}
    rows = await session.execute(select(
        PharmacyDispenseItem.prescription_item_id,
        func.sum(PharmacyDispenseItem.internal_confirmed_quantity + PharmacyDispenseItem.outside_purchase_quantity),
    ).join(PharmacyDispense, PharmacyDispense.id == PharmacyDispenseItem.dispense_id).where(
        PharmacyDispense.pharmacy_queue_id == dispense.pharmacy_queue_id, PharmacyDispense.id != dispense.id,
        PharmacyDispense.status.in_(FINISHED_DISPENSES),
    ).group_by(PharmacyDispenseItem.prescription_item_id))
    return {item_id: Decimal(str(quantity)) for item_id, quantity in rows}


async def finish_order(session: AsyncSession, dispense: PharmacyDispense, finished_by: uuid.UUID | None) -> None:
    """Move the order on once its dispense is over: dispensed, or part-dispensed while a medicine is still owed."""
    if dispense.pharmacy_queue_id is None:
        return
    queue = await session.scalar(select(PharmacyQueue).where(PharmacyQueue.id == dispense.pharmacy_queue_id))
    if queue is None:
        return
    items = (await session.scalars(select(PharmacyDispenseItem).where(
        PharmacyDispenseItem.dispense_id == dispense.id))).all()
    queue.status = "partially_dispensed" if any(outstanding(item) > 0 for item in items) else "dispensed"
    queue.dispensed_at = dispense.completed_at
    if dispense.status == "OUTSIDE_FULFILLED":
        queue.notes = "Bought outside: nothing given from stock"
    await follow_pharmacy(session, queue, {"sub": str(finished_by)})


async def reopen_order(session: AsyncSession, dispense: PharmacyDispense, status: str, user_id: uuid.UUID | None) -> None:
    """Put the order in ``status`` when its dispense ends without giving anything; what was given before stays given."""
    if dispense.pharmacy_queue_id is None:
        return
    queue = await session.scalar(select(PharmacyQueue).where(PharmacyQueue.id == dispense.pharmacy_queue_id))
    if queue is not None:
        queue.status = "partially_dispensed" if await given_before(session, dispense) else status
        await follow_pharmacy(session, queue, {"sub": str(user_id)} if user_id else None)


async def resolve_billable_pharmacy_line_items(
    session: AsyncSession,
    *,
    dispense_items: list[PharmacyDispenseItem],
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """One bill line per batch (HMS-R014). Everything comes from the allocated batch and the product given: quantity,
    price, tax, batch, expiry and maker. Medicine bought outside is not on the bill."""
    rows = (await session.execute(
        select(PharmacyDispenseAllocation, InventoryBatch).join(
            InventoryBatch, InventoryBatch.id == PharmacyDispenseAllocation.inventory_batch_id,
        ).where(
            PharmacyDispenseAllocation.dispense_item_id.in_([item.id for item in dispense_items]),
            PharmacyDispenseAllocation.tenant_id == tenant_id,
            PharmacyDispenseAllocation.facility_id == facility_id,
            PharmacyDispenseAllocation.status.in_(("RESERVED", "CONSUMED")),
            PharmacyDispenseAllocation.confirmed_dispensed_quantity > 0,
            InventoryBatch.tenant_id == tenant_id,
            InventoryBatch.facility_id == facility_id,
        ).order_by(InventoryBatch.expiry_date.asc().nulls_last(), InventoryBatch.id)
    )).all()
    lines: list[dict[str, Any]] = []
    for item in dispense_items:
        mine = [(allocation, batch) for allocation, batch in rows if allocation.dispense_item_id == item.id]
        allocated = sum((allocation.confirmed_dispensed_quantity for allocation, _ in mine), Decimal("0"))
        if allocated != (item.internal_confirmed_quantity or 0):
            raise ValueError("No allocated pharmacy batch is available for billing")
        product_id = given_product_id(item)
        product = await session.get(MedicineProduct, product_id) if product_id and mine else None
        maker = await session.get(Manufacturer, product.manufacturer_id) if product and product.manufacturer_id else None
        for allocation, batch in mine:
            if batch.mrp is None:
                raise ValueError("Pharmacy batch price is missing")
            quantity = allocation.confirmed_dispensed_quantity
            lines.append({
                "dispense_item_id": str(item.id),
                "prescription_item_id": str(item.prescription_item_id),
                "allocation_id": str(allocation.id),
                "name": product_name(product, item.prescribed_name_snapshot) if item.substitution_flag else item.prescribed_name_snapshot,
                "mfr": maker.name if maker else "",
                "batch": batch.batch_number,
                "expiry": batch.expiry_date.strftime("%m/%Y") if batch.expiry_date else "",
                "qty": float(quantity),
                "mrp": float(batch.mrp),
                "gst_pct": float(product.gst_rate) if product and product.gst_rate is not None else 0.0,
                "dis_pct": 0.0,
                "total": float(quantity * batch.mrp),
            })
    if not lines:
        raise ValueError("No hospital-supplied pharmacy quantity is billable")
    return lines


def product_name(product: MedicineProduct | None, fallback: str) -> str:
    if product is None:
        return fallback
    return " ".join(part for part in (product.brand_name or product.code, product.strength) if part)


async def _scoped_location(
    session: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    pharmacy_location_id: uuid.UUID,
) -> PharmacyLocation:
    location = await session.scalar(
        select(PharmacyLocation).where(
            PharmacyLocation.id == pharmacy_location_id,
            PharmacyLocation.tenant_id == tenant_id,
            PharmacyLocation.facility_id == facility_id,
            PharmacyLocation.active == True,  # noqa: E712
        )
    )
    if location is None:
        raise ValueError("Pharmacy location is missing, inactive, or outside the tenant facility")
    return location


async def start_pharmacy_dispense(
    session: AsyncSession,
    *,
    queue_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    pharmacy_location_id: uuid.UUID,
    started_by: uuid.UUID,
) -> PharmacyDispense:
    queue = await session.get(PharmacyQueue, queue_id, with_for_update=True)  # an order being cancelled is not started
    if queue is None:
        raise ValueError("Pharmacy queue item not found")
    if queue.status in {"cancelled", "dispensed", "out_of_stock"}:
        raise ValueError("Pharmacy queue item is not available for intake")
    await _scoped_location(
        session,
        tenant_id=tenant_id,
        facility_id=facility_id,
        pharmacy_location_id=pharmacy_location_id,
    )
    prescription = await session.get(Prescription, queue.prescription_id)
    if prescription is None or prescription.status.lower() != "finalized":
        raise ValueError("Prescription is not finalized")
    visit = await session.get(Visit, prescription.visit_id)
    if visit is None:
        raise ValueError("Prescription visit not found")

    existing = await current_dispense(session, queue, tenant_id)
    if existing is not None:
        return existing

    dispense = PharmacyDispense(
        tenant_id=tenant_id,
        facility_id=facility_id,
        pharmacy_location_id=pharmacy_location_id,
        prescription_id=prescription.id,
        prescription_version=prescription.version,
        visit_id=visit.id,
        patient_id=visit.patient_id,
        pharmacy_queue_id=queue.id,
        classification="OPD_PRESCRIPTION",
        status="DRAFT",
        started_at=datetime.now(timezone.utc),
        started_by=started_by,
        created_by=started_by,
        updated_by=started_by,
    )
    session.add(dispense)
    queue.status = "dispensing"
    queue.dispensing_started_at = dispense.started_at
    await session.flush()
    await follow_pharmacy(session, queue, {"sub": str(started_by)})
    return dispense


async def validate_pharmacy_dispense(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    validated_by: uuid.UUID,
) -> PharmacyDispense:
    dispense = await session.scalar(
        select(PharmacyDispense).where(
            PharmacyDispense.id == dispense_id,
            PharmacyDispense.tenant_id == tenant_id,
            PharmacyDispense.facility_id == facility_id,
        )
    )
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    await _scoped_location(
        session,
        tenant_id=tenant_id,
        facility_id=facility_id,
        pharmacy_location_id=dispense.pharmacy_location_id,
    )
    prescription = await session.get(Prescription, dispense.prescription_id)
    if prescription is None or prescription.status.lower() != "finalized":
        raise ValueError("Prescription is not finalized")
    if prescription.version != dispense.prescription_version:
        raise ValueError("Prescription version has changed")
    visit = await session.get(Visit, prescription.visit_id)
    if visit is None or visit.id != dispense.visit_id or visit.patient_id != dispense.patient_id:
        raise ValueError("Prescription encounter does not match dispense")
    if dispense.status == "VALIDATED":
        return dispense
    if dispense.status != "DRAFT":
        raise ValueError("Pharmacy dispense is not awaiting validation")

    items = (await session.execute(
        select(PrescriptionItem).where(
            PrescriptionItem.prescription_id == prescription.id,
            PrescriptionItem.superseded_at.is_(None),
        )
    )).scalars().all()
    if not items:
        raise ValueError("Prescription has no medicine items")
    supplied = await _supplied_before(session, dispense)
    for prescription_item in items:
        raw_quantity = prescription_item.final_quantity or prescription_item.quantity
        quantity = _decimal_quantity(raw_quantity) - supplied.get(prescription_item.id, Decimal("0"))
        if quantity <= 0:      # given in full by an earlier dispense
            continue
        session.add(PharmacyDispenseItem(
            dispense_id=dispense.id,
            prescription_item_id=prescription_item.id,
            prescribed_medicine_product_id=prescription_item.medicine_product_id,
            prescribed_medicine_master_id=prescription_item.medicine_master_id,
            prescribed_name_snapshot=prescription_item.medicine,
            prescribed_strength_snapshot=prescription_item.strength_snapshot or prescription_item.strength,
            prescribed_dosage_form_snapshot=prescription_item.dosage_form_snapshot or prescription_item.dosage_form,
            prescribed_route_snapshot=prescription_item.route_snapshot or prescription_item.route,
            prescribed_quantity=quantity,
            internal_requested_quantity=Decimal("0"),
            internal_confirmed_quantity=Decimal("0"),
            outside_purchase_quantity=Decimal("0"),
            no_substitution_applied=prescription_item.no_substitution,
            status="PENDING",
            created_by=validated_by,
            updated_by=validated_by,
        ))
    dispense.status = "VALIDATED"
    dispense.updated_by = validated_by
    await session.flush()
    return dispense


async def free_batches(session: AsyncSession, dispense: PharmacyDispense, product_ids: set[uuid.UUID],
                       reference_date: date) -> list[InventoryBatch]:
    """Batches at the dispense's location that still have stock to give, first expiry first."""
    return list((await session.scalars(select(InventoryBatch).where(
        InventoryBatch.tenant_id == dispense.tenant_id,
        InventoryBatch.facility_id == dispense.facility_id,
        InventoryBatch.pharmacy_location_id == dispense.pharmacy_location_id,
        InventoryBatch.medicine_id.in_(product_ids),
        InventoryBatch.status == "ACTIVE",
        InventoryBatch.frozen_by_count_id.is_(None),
        InventoryBatch.available_quantity > InventoryBatch.reserved_quantity,
        (InventoryBatch.expiry_date.is_(None) | (InventoryBatch.expiry_date >= reference_date)),
    ).order_by(InventoryBatch.expiry_date.asc().nulls_last(), InventoryBatch.id.asc()))).all())


async def propose_pharmacy_allocations(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    proposed_by: uuid.UUID,
    requested_quantities: dict[uuid.UUID, Decimal] | None = None,
    as_of_date: date | None = None,
) -> PharmacyDispense:
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ))
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status != "VALIDATED":
        raise ValueError("Pharmacy dispense must be validated before allocation")

    items = (await session.execute(select(PharmacyDispenseItem).where(
        PharmacyDispenseItem.dispense_id == dispense.id,
    ))).scalars().all()
    reference_date = as_of_date or await hospital_today(session)
    for item in items:
        requested = Decimal(str((requested_quantities or {}).get(item.id, item.prescribed_quantity)))
        if requested < 0:
            raise ValueError("Requested internal quantity cannot be negative")
        if requested > item.prescribed_quantity:
            raise ValueError("Requested internal quantity exceeds prescribed quantity")
        previous = (await session.execute(select(PharmacyDispenseAllocation).where(
            PharmacyDispenseAllocation.dispense_item_id == item.id,
            PharmacyDispenseAllocation.status == "PROPOSED",
        ))).scalars().all()
        if any(allocation.confirmed_dispensed_quantity > 0 for allocation in previous):
            raise ValueError("Confirmed allocations cannot be replaced")
        for allocation in previous:
            await session.delete(allocation)

        item.internal_requested_quantity = requested
        if requested == 0:
            continue
        product_id = given_product_id(item)
        if product_id is None:
            raise ValueError("Product-based medicine identity is required for FEFO allocation")
        batches = await free_batches(session, dispense, {product_id}, reference_date)
        remaining = requested
        for batch in batches:
            allocatable = batch.available_quantity - batch.reserved_quantity
            allocation_quantity = min(remaining, allocatable)
            if allocation_quantity <= 0:
                continue
            session.add(PharmacyDispenseAllocation(
                dispense_item_id=item.id,
                tenant_id=tenant_id,
                facility_id=facility_id,
                pharmacy_location_id=dispense.pharmacy_location_id,
                inventory_batch_id=batch.id,
                allocated_quantity=allocation_quantity,
                allocation_source="FEFO",
                status="PROPOSED",
            ))
            remaining -= allocation_quantity
            if remaining <= 0:
                break
        if remaining > 0:
            item.status = "PARTIAL"
    dispense.updated_by = proposed_by
    await session.flush()
    return dispense


async def create_stock_reservations(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    reserved_by: uuid.UUID,
    now: datetime | None = None,
    ttl_minutes: int | None = None,
) -> list[PharmacyStockReservation]:
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ))
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status != "VALIDATED":
        raise ValueError("Pharmacy dispense must be validated before reservation")
    allocations = (await session.execute(select(PharmacyDispenseAllocation).where(
        PharmacyDispenseAllocation.dispense_item_id.in_(
            select(PharmacyDispenseItem.id).where(PharmacyDispenseItem.dispense_id == dispense.id)
        ),
        PharmacyDispenseAllocation.status == "PROPOSED",
    ).order_by(PharmacyDispenseAllocation.inventory_batch_id))).scalars().all()   # batches are always locked in id order
    if not allocations:
        raise ValueError("No proposed allocations to reserve")

    reserved_at = now or datetime.now(timezone.utc)
    expires_at = reserved_at + timedelta(minutes=ttl_minutes if ttl_minutes is not None else settings.PHARMACY_RESERVATION_TTL_MINUTES)
    reservations = []
    for allocation in allocations:
        batch = await session.scalar(select(InventoryBatch).where(
            InventoryBatch.id == allocation.inventory_batch_id,
            InventoryBatch.tenant_id == tenant_id,
            InventoryBatch.facility_id == facility_id,
            InventoryBatch.pharmacy_location_id == dispense.pharmacy_location_id,
        ).with_for_update())
        if batch is None:
            raise ValueError("Inventory batch not found")
        assert_inventory_batch_not_frozen(batch)
        active_reserved = batch.reserved_quantity or Decimal("0")
        if batch.status != "ACTIVE" or (batch.expiry_date is not None and batch.expiry_date < reserved_at.date()):
            raise ValueError("Inventory batch is expired or inactive")
        if batch.available_quantity - active_reserved < allocation.allocated_quantity:
            raise ValueError("Insufficient available stock for reservation")
        existing = await session.scalar(select(PharmacyStockReservation).where(
            PharmacyStockReservation.dispense_item_id == allocation.dispense_item_id,
            PharmacyStockReservation.inventory_batch_id == batch.id,
            PharmacyStockReservation.status == "ACTIVE",
        ))
        if existing is not None:
            reservations.append(existing)
            continue
        batch.reserved_quantity = active_reserved + allocation.allocated_quantity
        reservation = PharmacyStockReservation(
            tenant_id=tenant_id, facility_id=facility_id,
            pharmacy_location_id=batch.pharmacy_location_id,
            dispense_id=dispense.id, dispense_item_id=allocation.dispense_item_id,
            inventory_batch_id=batch.id, quantity=allocation.allocated_quantity,
            status="ACTIVE", reserved_at=reserved_at, reserved_by=reserved_by,
            expires_at=expires_at,
        )
        allocation.status = "RESERVED"
        session.add(reservation)
        reservations.append(reservation)
    dispense.status = "RESERVED"
    dispense.updated_by = reserved_by
    await session.flush()
    return reservations


async def release_stock_reservation(
    session: AsyncSession,
    *,
    reservation_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    released_by: uuid.UUID | None = None,
    reason: str = "Reservation released",
    status: str = "RELEASED",
) -> PharmacyStockReservation:
    reservation = await session.scalar(select(PharmacyStockReservation).where(
        PharmacyStockReservation.id == reservation_id,
        PharmacyStockReservation.tenant_id == tenant_id,
        PharmacyStockReservation.facility_id == facility_id,
    ))
    if reservation is None:
        raise ValueError("Stock reservation not found")
    if reservation.status != "ACTIVE":
        return reservation
    batch = await session.scalar(select(InventoryBatch).where(
        InventoryBatch.id == reservation.inventory_batch_id,
        InventoryBatch.tenant_id == tenant_id,
        InventoryBatch.facility_id == facility_id,
    ).with_for_update())
    if batch is None or batch.reserved_quantity < reservation.quantity:
        raise ValueError("Reservation balance is inconsistent")
    assert_inventory_batch_not_frozen(batch)
    batch.reserved_quantity -= reservation.quantity
    reservation.status = status
    reservation.released_at = datetime.now(timezone.utc)
    reservation.released_by = released_by
    reservation.release_reason = reason
    await session.flush()
    return reservation


async def _active_reservations(session: AsyncSession, dispense_id: uuid.UUID) -> list[PharmacyStockReservation]:
    return list((await session.scalars(select(PharmacyStockReservation).where(
        PharmacyStockReservation.dispense_id == dispense_id,
        PharmacyStockReservation.status == "ACTIVE",
    ).order_by(PharmacyStockReservation.inventory_batch_id))).all())


async def release_dispense_reservations(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    released_by: uuid.UUID | None = None,
    reason: str = "Pharmacy billing cancelled",
    current_user: dict | None = None,
    refund_shift=None,
) -> PharmacyDispense:
    """Cancel a dispense that has not left the shelf. A paid bill is refunded through a credit note (A-50);
    ``refund_shift`` is the refunder's open cash shift when the money is handed back at the counter."""
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ).with_for_update())
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status == "CONFIRMED":
        raise ValueError("Medicine has already been dispensed. Use patient return workflow.")
    if dispense.status in {"CANCELLED", "EXPIRED"}:
        return dispense

    invoice = None
    if dispense.invoice_id is not None:
        invoice = await session.scalar(select(Invoice).where(Invoice.id == dispense.invoice_id).with_for_update())
    if invoice is not None and invoice.status == "paid" and dispense.billing_status == "AUTHORIZED":
        # A-50: the money goes back through a credit note (GST reversed per line) and a refund stamped with the
        # refunder's cash shift when it is handed back at the counter.

        channel = await refund_channel(session, invoice)
        refunder = current_user or {"sub": str(released_by)}
        await issue_credit_note(session, invoice, refunder, reason=reason,  # BillingControlError is a ValueError
                                payment_method=channel.payment_method, shift=refund_shift)

    reservations = await _active_reservations(session, dispense.id)
    for reservation in reservations:
        await release_stock_reservation(
            session,
            reservation_id=reservation.id,
            tenant_id=tenant_id,
            facility_id=facility_id,
            released_by=released_by,
            reason=reason,
            status="CANCELLED",
        )
    dispense.status = "CANCELLED"
    dispense.billing_status = "CANCELLED"
    dispense.cancelled_at = datetime.now(timezone.utc)
    dispense.cancelled_by = released_by
    dispense.cancellation_reason = reason
    dispense.updated_by = released_by
    await reopen_order(session, dispense, "cancelled", released_by)
    await session.flush()
    return dispense


async def expired_hold_ids(session: AsyncSession, now: datetime) -> list[uuid.UUID]:
    """Dispenses that hold stock past its time."""
    return list((await session.scalars(select(PharmacyStockReservation.dispense_id).where(
        PharmacyStockReservation.status == "ACTIVE", PharmacyStockReservation.expires_at <= now,
    ).distinct())).all())


async def expire_dispense_hold(session: AsyncSession, dispense_id: uuid.UUID, *, now: datetime,
                               released_by: uuid.UUID | None = None) -> int:
    """HMS-R015: give back the stock a dispense has held too long and return its order to the queue. Returns the number
    of holds released.

    Nothing is released once money is in, or may be on its way: a paid or part-paid bill, and a bill with an online
    payment request, which the patient can still pay. The bill is locked first, then the dispense, as a payment does;
    a row that is locked just now is being worked on and is left for the next run."""
    invoice_id = await session.scalar(select(PharmacyDispense.invoice_id).where(PharmacyDispense.id == dispense_id))
    invoice = None
    if invoice_id is not None:
        invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id)
                                       .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if invoice is None:
            return 0
    dispense = await session.scalar(select(PharmacyDispense).where(PharmacyDispense.id == dispense_id)
                                    .with_for_update(skip_locked=True).execution_options(populate_existing=True))
    if dispense is None or dispense.invoice_id != invoice_id or dispense.status in FINISHED_DISPENSES + DEAD_DISPENSES:
        return 0
    open_bill = invoice is not None and invoice.status not in CLOSED_INVOICE_STATUSES
    if open_bill and (invoice.status == "paid" or (invoice.paid_amount or 0) > 0 or invoice.razorpay_order_id):
        return 0
    if invoice is None and dispense.billing_status == "AUTHORIZED":
        return 0
    reservations = await _active_reservations(session, dispense.id)
    if not reservations or min(as_utc(reservation.expires_at) for reservation in reservations) > now:
        return 0
    for reservation in reservations:
        await release_stock_reservation(
            session, reservation_id=reservation.id, tenant_id=dispense.tenant_id, facility_id=dispense.facility_id,
            released_by=released_by, reason=HOLD_EXPIRED, status="EXPIRED")
    if open_bill:
        mark_cancelled(invoice, cancelled_by=released_by, approved_by=released_by, reason=HOLD_EXPIRED)
    dispense.status = "EXPIRED"
    dispense.billing_status = "EXPIRED"
    dispense.cancelled_at = now
    dispense.cancelled_by = released_by
    dispense.cancellation_reason = HOLD_EXPIRED
    dispense.updated_by = released_by
    await reopen_order(session, dispense, "pending", released_by)
    record_audit(session, user_id=released_by, tenant_id=dispense.tenant_id, facility_id=dispense.facility_id,
                 action="STOCK_HOLD_EXPIRED", resource_type="pharmacy_dispense", resource_id=dispense.id,
                 patient_id=dispense.patient_id, visit_id=dispense.visit_id,
                 new_value={"status": "EXPIRED", "holds_released": len(reservations),
                            "invoice_id": str(invoice_id) if open_bill else None})
    await session.flush()
    return len(reservations)


def _item_status(item: PharmacyDispenseItem) -> str:
    if outstanding(item) <= 0:
        return "FULFILLED"
    return "PARTIAL" if item.internal_confirmed_quantity or item.outside_purchase_quantity else "PENDING"


async def refuse_part_filled_controlled(session: AsyncSession, item: PharmacyDispenseItem, quantity: Decimal) -> None:
    """A controlled medicine is given in full or not at all: part-filling it has rules HMS does not cover."""
    if quantity in (0, item.prescribed_quantity) or given_product_id(item) is None:
        return
    product = await session.get(MedicineProduct, given_product_id(item))
    if product is not None and product.is_controlled_drug:
        raise ValueError(f"{item.prescribed_name_snapshot} is a controlled medicine: give the full quantity or none")


async def _confirm_internal_fulfillment(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    confirmed_by: uuid.UUID,
    allow_partial: bool,
) -> PharmacyDispense:
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ))
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    expected_status = "PARTIALLY_FULFILLED" if allow_partial else "READY_FOR_BILLING"
    if dispense.status == expected_status:
        return dispense
    if dispense.status != "RESERVED":
        raise ValueError("Pharmacy dispense must have active reservations")

    items = (await session.execute(select(PharmacyDispenseItem).where(
        PharmacyDispenseItem.dispense_id == dispense.id,
    ))).scalars().all()
    if not items:
        raise ValueError("Pharmacy dispense has no items")
    for item in items:
        allocations = (await session.execute(select(PharmacyDispenseAllocation).where(
            PharmacyDispenseAllocation.dispense_item_id == item.id,
            PharmacyDispenseAllocation.status == "RESERVED",
        ))).scalars().all()
        confirmed_quantity = sum((allocation.allocated_quantity for allocation in allocations), Decimal("0"))
        if confirmed_quantity <= 0 and not allow_partial:
            raise ValueError("Every dispense item requires an active internal reservation")
        if confirmed_quantity > item.prescribed_quantity:
            raise ValueError("Reserved quantity exceeds prescribed quantity")
        if not allow_partial and confirmed_quantity != item.prescribed_quantity:
            raise ValueError("Full internal fulfillment requires complete reserved coverage")
        await refuse_part_filled_controlled(session, item, confirmed_quantity)
        for allocation in allocations:
            allocation.confirmed_dispensed_quantity = allocation.allocated_quantity
        item.internal_confirmed_quantity = confirmed_quantity
        item.status = _item_status(item)
    if not any(item.internal_confirmed_quantity > 0 for item in items):
        raise ValueError("Every dispense item requires an active internal reservation")
    if allow_partial and all(item.internal_confirmed_quantity == item.prescribed_quantity for item in items):
        raise ValueError("Partial fulfillment requires less than the prescribed quantity")

    dispense.fulfillment_mode = "PARTIAL_INTERNAL" if allow_partial else "FULL_INTERNAL"
    dispense.status = expected_status
    dispense.billing_status = "PENDING"
    dispense.ready_for_billing_at = datetime.now(timezone.utc)
    dispense.ready_for_billing_by = confirmed_by
    dispense.updated_by = confirmed_by
    await session.flush()
    return dispense


async def confirm_full_internal_fulfillment(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    confirmed_by: uuid.UUID,
) -> PharmacyDispense:
    return await _confirm_internal_fulfillment(
        session,
        dispense_id=dispense_id,
        tenant_id=tenant_id,
        facility_id=facility_id,
        confirmed_by=confirmed_by,
        allow_partial=False,
    )


async def confirm_partial_internal_fulfillment(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    confirmed_by: uuid.UUID,
) -> PharmacyDispense:
    return await _confirm_internal_fulfillment(
        session,
        dispense_id=dispense_id,
        tenant_id=tenant_id,
        facility_id=facility_id,
        confirmed_by=confirmed_by,
        allow_partial=True,
    )


async def confirm_outside_purchase_fulfillment(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    quantities: dict[uuid.UUID, Decimal],
    confirmed_by: uuid.UUID,
) -> PharmacyDispense:
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ))
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status not in {"VALIDATED", "RESERVED", "PARTIALLY_FULFILLED"}:
        raise ValueError("Pharmacy dispense is not awaiting fulfillment")
    prescription = await session.get(Prescription, dispense.prescription_id)
    if prescription is None or prescription.version != dispense.prescription_version:
        raise ValueError("Prescription version has changed")
    items = (await session.execute(select(PharmacyDispenseItem).where(
        PharmacyDispenseItem.dispense_id == dispense.id,
    ))).scalars().all()
    if not items:
        raise ValueError("Pharmacy dispense has no items")
    for item in items:
        outside_quantity = quantities.get(item.id, Decimal("0"))
        outside_quantity = Decimal(str(outside_quantity))
        if outside_quantity < 0:
            raise ValueError("Outside purchase quantity cannot be negative")
        remaining = item.prescribed_quantity - item.internal_confirmed_quantity - item.outside_purchase_quantity
        if outside_quantity > remaining:
            raise ValueError("Outside purchase quantity exceeds remaining prescription quantity")
        item.outside_purchase_quantity += outside_quantity
        item.status = _item_status(item)
    fully_fulfilled = all(
        item.internal_confirmed_quantity + item.outside_purchase_quantity == item.prescribed_quantity
        for item in items
    )
    has_internal = any(item.internal_confirmed_quantity > 0 for item in items)
    dispense.status = "OUTSIDE_FULFILLED" if fully_fulfilled and not has_internal else (
        "PARTIALLY_FULFILLED" if not fully_fulfilled else "READY_FOR_BILLING"
    )
    dispense.fulfillment_mode = "OUTSIDE_PURCHASE" if not has_internal else "PARTIAL_MIXED"
    dispense.billing_status = "PENDING"
    dispense.updated_by = confirmed_by
    if dispense.status == "OUTSIDE_FULFILLED":
        await finish_outside_only(session, dispense, confirmed_by)
    await session.flush()
    return dispense


async def finish_outside_only(session: AsyncSession, dispense: PharmacyDispense, finished_by: uuid.UUID) -> None:
    """Nothing is given from the hospital's stock, so there is no bill to wait for: the dispense is over (HMS-R013)."""
    dispense.status = "OUTSIDE_FULFILLED"
    dispense.fulfillment_mode = "OUTSIDE_PURCHASE"
    dispense.billing_status = "NOT_REQUIRED"
    dispense.completed_at = datetime.now(timezone.utc)
    dispense.completed_by = dispense.updated_by = finished_by
    await finish_order(session, dispense, finished_by)


_EQUIVALENCE = ("generic_medicine_id", "strength", "unit", "dosage_form_id", "default_route_id")
_ON_FORMULARY = (HospitalFormulary.is_active.is_(True), HospitalFormulary.is_approved.is_(True),
                 HospitalFormulary.is_prescribable.is_(True))


def _equivalent(prescribed: MedicineProduct, replacement: MedicineProduct) -> bool:
    return all(getattr(prescribed, name) == getattr(replacement, name) for name in _EQUIVALENCE)


async def substitutes_for(session: AsyncSession, prescribed: list[MedicineProduct]) -> dict[uuid.UUID, list[MedicineProduct]]:
    """Products the pharmacist may give instead, per prescribed product: the rules of ``approve_pharmacy_substitution``."""
    if not prescribed:
        return {}
    candidates = (await session.scalars(select(MedicineProduct).where(
        MedicineProduct.generic_medicine_id.in_({product.generic_medicine_id for product in prescribed}),
        MedicineProduct.is_active.is_(True),
        MedicineProduct.id.in_(select(HospitalFormulary.medicine_product_id).where(*_ON_FORMULARY)),
    ).order_by(MedicineProduct.brand_name, MedicineProduct.id))).all()
    return {product.id: [other for other in candidates if other.id != product.id and _equivalent(product, other)
                         and (other.is_controlled_drug or not product.is_controlled_drug)] for product in prescribed}


async def approve_pharmacy_substitution(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    dispense_item_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    dispensed_medicine_product_id: uuid.UUID,
    substitution_reason: str,
    approved_by: uuid.UUID,
) -> PharmacyDispenseItem:
    if not substitution_reason.strip():
        raise ValueError("Substitution reason is required")
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ))
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status != "VALIDATED":      # later the prescribed product's stock is already held
        raise ValueError("Pharmacy dispense is not awaiting substitution")
    item = await session.scalar(select(PharmacyDispenseItem).where(
        PharmacyDispenseItem.id == dispense_item_id,
        PharmacyDispenseItem.dispense_id == dispense.id,
    ))
    if item is None:
        raise ValueError("Pharmacy dispense item not found")
    if item.no_substitution_applied:
        raise ValueError("Substitution is prohibited for this prescription item")
    if item.prescribed_medicine_product_id is None:
        raise ValueError("Substitution requires a product-based prescription")
    prescribed = await session.get(MedicineProduct, item.prescribed_medicine_product_id)
    replacement = await session.get(MedicineProduct, dispensed_medicine_product_id)
    if prescribed is None or replacement is None or not replacement.is_active:
        raise ValueError("Replacement medicine product is missing or inactive")
    if prescribed.id == replacement.id and item.substitution_flag:     # back to what the doctor wrote
        item.dispensed_medicine_product_id = item.substitution_reason = None
        item.substitution_approved_by = item.substitution_approved_at = None
        item.substitution_flag = False
        item.updated_by = approved_by
        await session.flush()
        return item
    if prescribed.id == replacement.id:
        raise ValueError("Replacement medicine must differ from prescribed medicine")
    if not _equivalent(prescribed, replacement):
        raise ValueError("Replacement medicine is not clinically equivalent")
    eligible = await session.scalar(select(HospitalFormulary.id).where(
        HospitalFormulary.medicine_product_id == replacement.id, *_ON_FORMULARY))
    if eligible is None:
        raise ValueError("Replacement medicine is not an approved prescribable formulary product")
    if prescribed.is_controlled_drug and not replacement.is_controlled_drug:
        raise ValueError("Controlled medicine cannot be substituted with a non-controlled product")
    item.dispensed_medicine_product_id = replacement.id
    item.substitution_flag = True
    item.substitution_reason = substitution_reason.strip()
    item.substitution_approved_by = approved_by
    item.substitution_approved_at = datetime.now(timezone.utc)
    item.updated_by = approved_by
    await session.flush()
    return item


async def validate_billable_dispense_quantities(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    requested_total_quantity: Decimal | float | int,
) -> Decimal:
    """Validate that declared billing quantity never exceeds confirmed hospital-supplied quantity."""
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id,
        PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ))
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")

    items = (await session.execute(select(PharmacyDispenseItem).where(
        PharmacyDispenseItem.dispense_id == dispense.id,
    ))).scalars().all()
    if not items:
        raise ValueError("Pharmacy dispense has no items")

    confirmed_total = sum((item.internal_confirmed_quantity for item in items), Decimal("0"))
    outside_total = sum((item.outside_purchase_quantity for item in items), Decimal("0"))
    requested_total = Decimal(str(requested_total_quantity))

    if requested_total <= 0:
        raise ValueError("Billing quantity must be positive")
    if requested_total > confirmed_total + Decimal("0.000001"):
        if outside_total > 0:
            raise ValueError("Outside-purchase quantities cannot be billed as hospital-supplied items")
        raise ValueError("Billable quantity exceeds confirmed hospital-supplied quantity")
    return confirmed_total


async def authorize_pharmacy_billing(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    confirmed_by: uuid.UUID | None,
    invoice_id: uuid.UUID | None = None,
) -> PharmacyDispense:
    """Server-trust payment completion as billing authorization without consuming stock."""
    dispense = await session.scalar(
        select(PharmacyDispense).where(
            PharmacyDispense.id == dispense_id,
            PharmacyDispense.tenant_id == tenant_id,
            PharmacyDispense.facility_id == facility_id,
        ).with_for_update()
    )
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status == "CONFIRMED":
        dispense.billing_status = "AUTHORIZED"
        return dispense
    if dispense.status not in {"READY_FOR_BILLING", "PARTIALLY_FULFILLED"}:
        raise ValueError("Pharmacy dispense is not ready for billing authorization")

    invoice = None
    if invoice_id is not None:
        invoice = await session.get(Invoice, invoice_id)
    elif dispense.invoice_id is not None:
        invoice = await session.get(Invoice, dispense.invoice_id)
    if invoice is None:
        raise ValueError("Pharmacy invoice is required before billing can be authorized")
    if invoice.status != "paid":
        raise ValueError("Pharmacy billing must be paid before it can be authorized")
    if float(invoice.paid_amount) < float(invoice.total):
        raise ValueError("Pharmacy billing must be fully paid before it can be authorized")

    dispense.billing_status = "AUTHORIZED"
    dispense.updated_by = confirmed_by
    await session.flush()
    return dispense


async def confirm_dispense_stock_consumption(
    session: AsyncSession,
    *,
    dispense_id: uuid.UUID,
    tenant_id: uuid.UUID,
    facility_id: uuid.UUID,
    confirmed_by: uuid.UUID | None,
    billing_authorized: bool,
) -> PharmacyDispense:
    """Consume active reservations only after a paid, server-authorized billing state."""
    if not billing_authorized:
        raise ValueError("Billing authorization is required before stock consumption")

    dispense = await session.scalar(
        select(PharmacyDispense).where(
            PharmacyDispense.id == dispense_id,
            PharmacyDispense.tenant_id == tenant_id,
            PharmacyDispense.facility_id == facility_id,
        ).with_for_update()
    )
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status == "CONFIRMED":
        dispense.billing_status = "AUTHORIZED"
        return dispense
    if dispense.status not in {"READY_FOR_BILLING", "PARTIALLY_FULFILLED"}:
        raise ValueError("Pharmacy dispense is not ready for confirmation")

    invoice = None
    if dispense.invoice_id is not None:
        invoice = await session.get(Invoice, dispense.invoice_id)

    if dispense.billing_status != "AUTHORIZED":
        if invoice is None:
            raise ValueError("Pharmacy dispense has not been server-authorized for stock consumption")
        if invoice.status != "paid":
            raise ValueError("Pharmacy invoice must be paid before stock can be consumed")
        if float(invoice.paid_amount) < float(invoice.total):
            raise ValueError("Pharmacy invoice must be fully paid before stock can be consumed")
        raise ValueError("Pharmacy dispense has not been server-authorized for stock consumption")

    if invoice is not None:
        if invoice.status != "paid":
            raise ValueError("Pharmacy invoice must be paid before stock can be consumed")
        if float(invoice.paid_amount) < float(invoice.total):
            raise ValueError("Pharmacy invoice must be fully paid before stock can be consumed")

    allocations = (await session.execute(
        select(PharmacyDispenseAllocation).where(
            PharmacyDispenseAllocation.dispense_item_id.in_(
                select(PharmacyDispenseItem.id).where(PharmacyDispenseItem.dispense_id == dispense.id)
            ),
            PharmacyDispenseAllocation.status == "RESERVED",
        ).order_by(PharmacyDispenseAllocation.inventory_batch_id).with_for_update()
    )).scalars().all()
    if not allocations and dispense.status == "PARTIALLY_FULFILLED":
        return dispense
    if not allocations:
        raise ValueError("Pharmacy dispense has no reserved allocations")

    reservations = (await session.execute(
        select(PharmacyStockReservation).where(
            PharmacyStockReservation.dispense_id == dispense.id,
            PharmacyStockReservation.status == "ACTIVE",
        ).order_by(PharmacyStockReservation.inventory_batch_id).with_for_update()
    )).scalars().all()
    reservations_by_batch = {(reservation.dispense_item_id, reservation.inventory_batch_id): reservation
                             for reservation in reservations}      # one batch can serve two prescription lines
    batch_ids = sorted({allocation.inventory_batch_id for allocation in allocations})
    batches = (await session.execute(
        select(InventoryBatch).where(
            InventoryBatch.id.in_(batch_ids),
            InventoryBatch.tenant_id == tenant_id,
            InventoryBatch.facility_id == facility_id,
            InventoryBatch.pharmacy_location_id == dispense.pharmacy_location_id,
        ).order_by(InventoryBatch.id).with_for_update()
    )).scalars().all()
    batches_by_id = {batch.id: batch for batch in batches}
    for batch in batches:
        assert_inventory_batch_not_frozen(batch)

    today = await hospital_today(session)
    for allocation in allocations:
        reservation = reservations_by_batch.get((allocation.dispense_item_id, allocation.inventory_batch_id))
        batch = batches_by_id.get(allocation.inventory_batch_id)
        quantity = allocation.confirmed_dispensed_quantity
        if reservation is None or batch is None or reservation.quantity < quantity:
            raise ValueError("Active reservation does not cover the confirmed allocation")
        if batch.status != "ACTIVE" or (batch.expiry_date is not None and batch.expiry_date < today):
            raise ValueError("Inventory batch is expired or inactive")
        if batch.status != "ACTIVE":
            raise ValueError("Recalled or inactive inventory batch cannot be dispensed")
        if batch.available_quantity < quantity or batch.reserved_quantity < quantity:
            raise ValueError("Insufficient reserved stock for confirmation")

        previous_balance = batch.available_quantity
        batch.available_quantity -= quantity
        batch.reserved_quantity -= quantity
        reservation.status = "CONSUMED"
        reservation.consumed_at = datetime.now(timezone.utc)
        reservation.consumed_by = confirmed_by
        allocation.status = "CONSUMED"
        existing_transaction = await session.scalar(select(StockTransaction).where(
            StockTransaction.reference_type == "pharmacy_dispense",
            StockTransaction.reference_id == allocation.id,
            StockTransaction.transaction_type == "DISPENSE",
        ))
        if existing_transaction is None:
            transaction = StockTransaction(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                facility_id=facility_id,
                pharmacy_location_id=batch.pharmacy_location_id,
                medicine_id=batch.medicine_id,
                inventory_batch_id=batch.id,
                transaction_type="DISPENSE",
                quantity=-quantity,
                previous_balance=previous_balance,
                new_balance=batch.available_quantity,
                reference_type="pharmacy_dispense",
                reference_id=allocation.id,
                reason="Confirmed pharmacy dispensing",
                performed_by=confirmed_by,
            )
            session.add(transaction)
            # Flush the transaction row first so FK assignment is always valid.
            await session.flush()
            allocation.stock_transaction_id = transaction.id
        else:
            allocation.stock_transaction_id = existing_transaction.id

    dispense.status = "CONFIRMED"
    dispense.billing_status = "AUTHORIZED"
    dispense.completed_at = datetime.now(timezone.utc)
    dispense.completed_by = confirmed_by
    dispense.updated_by = confirmed_by
    await finish_order(session, dispense, confirmed_by)
    await session.flush()
    return dispense