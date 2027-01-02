"""HMS-R056: corrections of pharmacy stock. One person asks with a reason, another one approves, and only then the
stock and its ledger change. Also the names that the stock screens show next to batches and movements."""
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable, Sequence

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.public.user import User
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.stock_adjustment_request import StockAdjustmentRequest
from app.models.tenant.stock_transaction import StockTransaction
from app.services.audit_service import record_audit
from app.services.inventory_service import check_adjustable, moves_balance, record_stock_adjustment


def _conflict(text: str) -> HTTPException:
    return HTTPException(status_code=409, detail=text)


def _actor(current_user: dict) -> uuid.UUID:
    return uuid.UUID(str(current_user["sub"]))


async def medicine_names(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    rows = await session.execute(
        select(MedicineProduct.id, MedicineProduct.brand_name, GenericMedicine.name, MedicineProduct.strength)
        .join(GenericMedicine, GenericMedicine.id == MedicineProduct.generic_medicine_id)
        .where(MedicineProduct.id.in_(set(ids))))
    return {key: " ".join(filter(None, (brand or generic, strength))) for key, brand, generic, strength in rows}


async def user_names(session: AsyncSession, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    rows = await session.execute(select(User.id, User.full_name).where(User.id.in_({i for i in ids if i})))
    return {uuid.UUID(str(key)): name for key, name in rows}


async def _batch_numbers(session: AsyncSession, ids: Iterable[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    return dict((await session.execute(
        select(InventoryBatch.id, InventoryBatch.batch_number).where(InventoryBatch.id.in_({i for i in ids if i})))).tuples().all())


def matching_medicines(text: str):
    """Ids of the medicines whose brand, generic name or code holds the text."""
    like = f"%{text.strip()}%"
    return select(MedicineProduct.id).join(GenericMedicine, GenericMedicine.id == MedicineProduct.generic_medicine_id).where(
        MedicineProduct.brand_name.ilike(like) | GenericMedicine.name.ilike(like) | MedicineProduct.code.ilike(like))


def _fields(row: Any) -> dict[str, Any]:
    return {c.key: getattr(row, c.key) for c in row.__table__.columns}


async def describe_batches(session: AsyncSession, batches: Sequence[InventoryBatch]) -> list[dict[str, Any]]:
    """Each batch with its medicine, and by how much it differs from what its movements add up to."""
    ids = [b.id for b in batches]
    names = await medicine_names(session, [b.medicine_id for b in batches])
    sums = dict((await session.execute(
        select(StockTransaction.inventory_batch_id, func.sum(StockTransaction.quantity))
        .where(StockTransaction.inventory_batch_id.in_(ids), moves_balance())
        .group_by(StockTransaction.inventory_batch_id))).tuples().all())
    return [{**_fields(b), "medicine_name": names.get(b.medicine_id), "is_being_counted": b.frozen_by_count_id is not None,
             "ledger_difference": Decimal(str(b.available_quantity or 0)) - Decimal(str(sums.get(b.id) or 0))} for b in batches]


async def describe_ledger(session: AsyncSession, rows: Sequence[StockTransaction]) -> list[dict[str, Any]]:
    names = await medicine_names(session, [r.medicine_id for r in rows])
    batches = await _batch_numbers(session, [r.inventory_batch_id for r in rows])
    approvers = dict((await session.execute(
        select(StockAdjustmentRequest.stock_transaction_id, StockAdjustmentRequest.decided_by)
        .where(StockAdjustmentRequest.stock_transaction_id.in_([r.id for r in rows])))).tuples().all())
    people = await user_names(session, [*(r.performed_by for r in rows), *approvers.values()])
    return [{**_fields(r), "medicine_name": names.get(r.medicine_id), "batch_number": batches.get(r.inventory_batch_id),
             "performed_by_name": people.get(r.performed_by), "approved_by_name": people.get(approvers.get(r.id))} for r in rows]


async def describe_requests(session: AsyncSession, rows: Sequence[StockAdjustmentRequest]) -> list[dict[str, Any]]:
    names = await medicine_names(session, [r.medicine_id for r in rows])
    batches = await _batch_numbers(session, [r.inventory_batch_id for r in rows])
    people = await user_names(session, [*(r.requested_by for r in rows), *(r.decided_by for r in rows)])
    return [{**_fields(r), "medicine_name": names.get(r.medicine_id), "batch_number": batches.get(r.inventory_batch_id),
             "requested_by_name": people.get(r.requested_by), "decided_by_name": people.get(r.decided_by)} for r in rows]


def _audit(session: AsyncSession, current_user: dict, action: str, row: StockAdjustmentRequest, old: str | None, reason: str | None) -> None:
    record_audit(session, current_user=current_user, action=action, resource_type="pharmacy_stock_adjustment", resource_id=row.id,
                 old_value={"status": old} if old else None, reason=reason,
                 new_value={"status": row.status, "quantity": str(row.quantity), "inventory_batch_id": str(row.inventory_batch_id),
                            "facility_id": str(row.facility_id), "pharmacy_location_id": str(row.pharmacy_location_id)})


async def ask(session: AsyncSession, *, tenant_id: uuid.UUID, facility_id: uuid.UUID, inventory_batch_id: uuid.UUID, quantity: Decimal,
              reference_id: uuid.UUID, reason: str, current_user: dict) -> StockAdjustmentRequest:
    batch = await session.scalar(select(InventoryBatch).where(
        InventoryBatch.id == inventory_batch_id, InventoryBatch.tenant_id == tenant_id, InventoryBatch.facility_id == facility_id,
    ).with_for_update())
    if batch is None:
        raise HTTPException(status_code=404, detail="Inventory batch not found")
    actor = _actor(current_user)
    known = await session.scalar(select(StockAdjustmentRequest).where(StockAdjustmentRequest.reference_id == reference_id))
    if known is not None:
        if (known.inventory_batch_id, known.quantity, known.reason, known.requested_by) != (batch.id, quantity, reason, actor):
            raise _conflict("This reference was already used for another adjustment")
        return known
    if await session.scalar(select(StockAdjustmentRequest.id).where(
            StockAdjustmentRequest.inventory_batch_id == batch.id, StockAdjustmentRequest.status == "PENDING")):
        raise _conflict("An adjustment of this batch is already waiting for approval")
    await check_adjustable(session, batch, quantity)
    row = StockAdjustmentRequest(
        id=uuid.uuid4(), tenant_id=tenant_id, facility_id=facility_id, pharmacy_location_id=batch.pharmacy_location_id,
        medicine_id=batch.medicine_id, inventory_batch_id=batch.id, reference_id=reference_id, quantity=quantity,
        balance_when_asked=batch.available_quantity, reason=reason, status="PENDING", requested_by=actor,
        requested_at=datetime.now(timezone.utc))
    session.add(row)
    await session.flush()
    _audit(session, current_user, "REQUEST", row, None, reason)
    return row


async def _waiting(session: AsyncSession, request_id: uuid.UUID, tenant_id: uuid.UUID, facility_id: uuid.UUID) -> StockAdjustmentRequest:
    row = await session.scalar(select(StockAdjustmentRequest).where(
        StockAdjustmentRequest.id == request_id, StockAdjustmentRequest.tenant_id == tenant_id,
        StockAdjustmentRequest.facility_id == facility_id).with_for_update())
    if row is None:
        raise HTTPException(status_code=404, detail="Stock adjustment not found")
    if row.status != "PENDING":
        raise _conflict(f"This adjustment was already {row.status.lower()}")
    return row


def _close(row: StockAdjustmentRequest, status: str, actor: uuid.UUID, note: str | None) -> None:
    row.status, row.decided_by, row.decided_at, row.decision_note = status, actor, datetime.now(timezone.utc), note


async def decide(session: AsyncSession, request_id: uuid.UUID, *, tenant_id: uuid.UUID, facility_id: uuid.UUID, approve: bool,
                 note: str | None, current_user: dict) -> StockAdjustmentRequest:
    row = await _waiting(session, request_id, tenant_id, facility_id)
    actor = _actor(current_user)
    if actor == row.requested_by:
        raise HTTPException(status_code=403, detail="Another person must decide the adjustment that you asked for")
    if approve:
        # The stock may have moved since: the quantity is checked again against the balance of now.
        moved = await record_stock_adjustment(
            session, tenant_id=tenant_id, facility_id=facility_id, inventory_batch_id=row.inventory_batch_id, quantity=row.quantity,
            reference_id=row.id, reason=row.reason, performed_by=row.requested_by, commit=False)
        row.stock_transaction_id = moved.id
    _close(row, "APPROVED" if approve else "REJECTED", actor, note)
    await session.flush()
    _audit(session, current_user, "APPROVE" if approve else "REJECT", row, "PENDING", note)
    return row


async def withdraw(session: AsyncSession, request_id: uuid.UUID, *, tenant_id: uuid.UUID, facility_id: uuid.UUID,
                   current_user: dict) -> StockAdjustmentRequest:
    row = await _waiting(session, request_id, tenant_id, facility_id)
    if _actor(current_user) != row.requested_by:
        raise HTTPException(status_code=403, detail="Only the person who asked can withdraw it")
    _close(row, "WITHDRAWN", row.requested_by, None)
    await session.flush()
    _audit(session, current_user, "WITHDRAW", row, "PENDING", None)
    return row
