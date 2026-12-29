"""HMS-R013: what a pharmacist sees and decides for each medicine of an order.

For every line the pharmacist says how much to give from stock and how much the patient buys outside. Whatever is left
stays owed, and a later dispense of the same order gives it. The plan is applied in one transaction: stock is held and
the order becomes ready for billing, or nothing changes.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.manufacturer import Manufacturer
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.pharmacy_dispense import PharmacyDispense, PharmacyDispenseAllocation, PharmacyDispenseItem
from app.services import pharmacy_dispensing as dispensing

ZERO = Decimal("0")


@dataclass(frozen=True)
class LinePlan:
    give: Decimal = ZERO
    outside: Decimal = ZERO


async def _items(session: AsyncSession, dispense: PharmacyDispense) -> list[PharmacyDispenseItem]:
    return list((await session.scalars(select(PharmacyDispenseItem).where(
        PharmacyDispenseItem.dispense_id == dispense.id,
    ).order_by(PharmacyDispenseItem.created_at, PharmacyDispenseItem.id))).all())


def _batch(batch: InventoryBatch, quantity: Decimal) -> dict[str, Any]:
    return {"batch_number": batch.batch_number, "expiry_date": batch.expiry_date, "mrp": batch.mrp, "quantity": quantity}


async def dispense_lines(session: AsyncSession, dispense: PharmacyDispense, today: date) -> list[dict[str, Any]]:
    """The dispense's medicines with stock, batches, price and permitted substitutes at its location.

    Before stock is held ``batches`` lists what can be given, first expiry first. Afterwards it lists what was held
    or given."""
    items = await _items(session, dispense)
    choosing = dispense.status in ("DRAFT", "VALIDATED")
    wanted = {pid for item in items for pid in (item.prescribed_medicine_product_id, item.dispensed_medicine_product_id) if pid}
    products = {p.id: p for p in (await session.scalars(select(MedicineProduct).where(MedicineProduct.id.in_(wanted)))).all()}
    substitutes: dict[uuid.UUID, list[MedicineProduct]] = {}
    if choosing:
        substitutes = await dispensing.substitutes_for(session, [
            products[item.prescribed_medicine_product_id] for item in items
            if not item.no_substitution_applied and item.prescribed_medicine_product_id in products])

    free: dict[uuid.UUID, list[InventoryBatch]] = {}
    held: dict[uuid.UUID, list[dict[str, Any]]] = {}
    if choosing:
        stocked = wanted | {product.id for options in substitutes.values() for product in options}
        for batch in await dispensing.free_batches(session, dispense, stocked, today):
            free.setdefault(batch.medicine_id, []).append(batch)
    else:
        for allocation, batch in await session.execute(
            select(PharmacyDispenseAllocation, InventoryBatch)
            .join(InventoryBatch, InventoryBatch.id == PharmacyDispenseAllocation.inventory_batch_id)
            .where(PharmacyDispenseAllocation.dispense_item_id.in_([item.id for item in items]),
                   PharmacyDispenseAllocation.status.in_(("RESERVED", "CONSUMED")))
            .order_by(InventoryBatch.expiry_date.asc().nulls_last(), InventoryBatch.id)
        ):
            held.setdefault(allocation.dispense_item_id, []).append(_batch(batch, allocation.allocated_quantity))

    makers = {m.id: m.name for m in (await session.scalars(select(Manufacturer).where(
        Manufacturer.id.in_({p.manufacturer_id for p in products.values() if p.manufacturer_id})))).all()}

    def in_stock(product_id: uuid.UUID | None) -> Decimal:
        return sum((b.available_quantity - b.reserved_quantity for b in free.get(product_id, [])), ZERO)

    lines = []
    for item in items:
        product_id = dispensing.given_product_id(item)
        product = products.get(product_id)
        lines.append({
            **{name: getattr(item, name) for name in (
                "id", "prescription_item_id", "prescribed_medicine_product_id", "prescribed_name_snapshot",
                "prescribed_strength_snapshot", "prescribed_quantity", "internal_requested_quantity",
                "internal_confirmed_quantity", "outside_purchase_quantity", "no_substitution_applied", "status",
                "substitution_reason")},
            "substitute_name": dispensing.product_name(product, "") or None if item.substitution_flag else None,
            "manufacturer": makers.get(product.manufacturer_id) if product else None,
            "is_controlled_drug": bool(product and product.is_controlled_drug),
            "in_stock": in_stock(product_id) if choosing else None,
            "batches": [_batch(b, b.available_quantity - b.reserved_quantity) for b in free.get(product_id, [])]
                       if choosing else held.get(item.id, []),
            "substitutes": [
                {"medicine_product_id": other.id, "name": dispensing.product_name(other, ""), "in_stock": in_stock(other.id)}
                for other in ([] if item.no_substitution_applied else substitutes.get(item.prescribed_medicine_product_id, []))],
        })
    return lines


async def prepare_supply(session: AsyncSession, *, dispense_id: uuid.UUID, tenant_id: uuid.UUID, facility_id: uuid.UUID,
                         plan: dict[uuid.UUID, LinePlan], user_id: uuid.UUID, today: date) -> PharmacyDispense:
    """Hold the stock to give and record what is bought outside. Raises ValueError and changes nothing when the plan
    does not fit; the caller commits or rolls back."""
    scope = dict(dispense_id=dispense_id, tenant_id=tenant_id, facility_id=facility_id)
    dispense = await session.scalar(select(PharmacyDispense).where(
        PharmacyDispense.id == dispense_id, PharmacyDispense.tenant_id == tenant_id,
        PharmacyDispense.facility_id == facility_id,
    ).with_for_update().execution_options(populate_existing=True))
    if dispense is None:
        raise ValueError("Pharmacy dispense not found")
    if dispense.status != "VALIDATED":
        raise ValueError("The quantities on this order were already confirmed. Close the window and open the order again.")
    items = await _items(session, dispense)
    if unknown := set(plan) - {item.id for item in items}:
        raise ValueError(f"{len(unknown)} line(s) do not belong to this order")

    for item in items:
        line, name = plan.get(item.id, LinePlan()), item.prescribed_name_snapshot
        if line.give < 0 or line.outside < 0:
            raise ValueError(f"{name}: the quantity cannot be negative")
        if line.give + line.outside > item.prescribed_quantity:
            raise ValueError(f"{name}: more than the prescribed quantity")
        await dispensing.refuse_part_filled_controlled(session, item, line.give)
        item.outside_purchase_quantity = line.outside
    if not any(line.give or line.outside for line in plan.values()):
        raise ValueError("Enter what to give, or what the patient buys outside")

    if not any(line.give for line in plan.values()):
        for item in items:
            item.status = "FULFILLED" if dispensing.outstanding(item) <= 0 else "PENDING"
        await dispensing.finish_outside_only(session, dispense, user_id)
        await session.flush()
        return dispense

    give = {item.id: plan.get(item.id, LinePlan()).give for item in items}
    await dispensing.propose_pharmacy_allocations(session, **scope, proposed_by=user_id, requested_quantities=give,
                                                  as_of_date=today)
    allocated: dict[uuid.UUID, Decimal] = {}
    for item_id, quantity in await session.execute(select(
        PharmacyDispenseAllocation.dispense_item_id, PharmacyDispenseAllocation.allocated_quantity,
    ).where(PharmacyDispenseAllocation.dispense_item_id.in_(list(give)), PharmacyDispenseAllocation.status == "PROPOSED")):
        allocated[item_id] = allocated.get(item_id, ZERO) + quantity
    for item in items:
        if allocated.get(item.id, ZERO) < give[item.id]:
            raise ValueError(f"{item.prescribed_name_snapshot}: only {allocated.get(item.id, ZERO).normalize():f} in stock now")
    await dispensing.create_stock_reservations(session, **scope, reserved_by=user_id)

    short = any(give[item.id] < item.prescribed_quantity for item in items)
    confirm = (dispensing.confirm_partial_internal_fulfillment if short else dispensing.confirm_full_internal_fulfillment)
    dispense = await confirm(session, **scope, confirmed_by=user_id)
    if any(item.outside_purchase_quantity for item in items):
        dispense.fulfillment_mode = "PARTIAL_MIXED"
    if all(dispensing.outstanding(item) <= 0 for item in items):
        dispense.status = "READY_FOR_BILLING"
    await session.flush()
    return dispense
