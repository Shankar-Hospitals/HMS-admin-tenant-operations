"""Shared server-authoritative snapshot logic for Lab Test Master orders.

Both the direct `/lab` order-creation endpoint and the doctor's prescription
lab-tests upsert must snapshot the SAME server-derived fields at order time —
client-supplied price or clinical metadata is never authoritative.
"""
import uuid
from datetime import date

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.lab_order import LabOrder
from app.models.tenant.lab_test_master import LabTestMaster
from app.services import lab_payment, tariff


async def snapshot_lab_test(session: AsyncSession, test_id: uuid.UUID, notes: str | None = None, *,
                            rate_plan_id: uuid.UUID | None = None, facility_id: uuid.UUID | None = None,
                            on: date | None = None) -> dict:
    """Validate an active controlled test and return its server-derived snapshot dict.

    A-13: the price is the tariff price for the visit's rate plan and facility on ``on`` (default: today,
    tenant time), falling back to the general plan; ``rate_plan_id`` in the snapshot is the plan it came from.
    """
    test_master = await session.get(LabTestMaster, test_id)
    if not test_master:
        raise HTTPException(status_code=404, detail=f"Lab test not found: {test_id}")
    if not test_master.is_active:
        raise HTTPException(status_code=400, detail=f"Lab test is inactive: {test_master.code}")
    price, priced_plan_id = await tariff.lab_test_price(
        session, test_master, rate_plan_id=rate_plan_id, facility_id=facility_id,
        on=on or await tariff.tenant_today(session),
    )
    return {
        "test_id": str(test_id),
        "test_code": test_master.code,
        "test_name": test_master.name,
        "category": test_master.category,
        "sample_type": test_master.sample_type,
        "unit": test_master.unit,
        "reference_range": test_master.reference_range,
        "price": float(price),  # JSON snapshot stays float until A-14 invoice lines
        "rate_plan_id": str(priced_plan_id) if priced_plan_id else None,
        "notes": notes,
    }


def reject_duplicate_test_ids(test_ids: list[uuid.UUID]) -> None:
    seen = set()
    for test_id in test_ids:
        key = str(test_id)
        if key in seen:
            raise HTTPException(status_code=400, detail="Duplicate lab test selected within one order")
        seen.add(key)


# No sample taken yet: the doctor can still change what is on the order.
EDITABLE_STATUSES = ("ordered", "sample_pending")


async def save_prescribed_lab_tests(session: AsyncSession, visit, uhid: str | None, requested: list) -> None:
    """Make the visit's lab orders match the tests on the prescription form, without touching started work (A-61).

    A test on an order the lab has started (sample taken, or later), that is on a bill, or that the patient declined at
    the desk (HMS-R070) stays there with its status and result, also when it is no longer on the form. The other tests go on the visit's unstarted order, or on a new one. The orders are
    locked, so a sample collected at the same moment is not overwritten.
    """
    reject_duplicate_test_ids([item.test_id for item in requested])
    orders = (await session.scalars(
        select(LabOrder).where(LabOrder.visit_id == visit.id, LabOrder.facility_id == visit.facility_id)
        .order_by(LabOrder.ordered_at).with_for_update()
    )).all()
    billed = await lab_payment.payments(session, orders)
    editable = [order for order in orders if order.status in EDITABLE_STATUSES and order.id not in billed
                and order.patient_package_id is None]     # A-31: a package's own order is the desk's, also after a refund
    started = {str(test.get("test_id")) for order in orders if order not in editable for test in order.tests or []}
    tests = [
        await snapshot_lab_test(session, item.test_id, notes=item.notes,
                                rate_plan_id=visit.rate_plan_id, facility_id=visit.facility_id)
        for item in requested if str(item.test_id) not in started
    ]
    if tests and not editable:
        session.add(LabOrder(id=uuid.uuid4(), visit_id=visit.id, facility_id=visit.facility_id, uhid=uhid,
                             tests=tests, status="ordered"))
    elif tests:
        editable[0].tests = tests
    for order in editable[1:] if tests else editable:   # every test left on it was taken off the form
        await session.delete(order)


async def visit_lab_tests(session: AsyncSession, visit_id: uuid.UUID) -> list[dict]:
    """The tests on all of the visit's lab orders, oldest order first, each test once."""
    orders = (await session.scalars(select(LabOrder).where(LabOrder.visit_id == visit_id)
                                    .order_by(LabOrder.ordered_at))).all()
    unique: dict[str, dict] = {}
    for order in orders:
        for test in order.tests or []:
            unique.setdefault(str(test.get("test_id") or test.get("test_name") or test.get("test")), test)
    return list(unique.values())
