"""Cancelling an order from the pharmacy queue also ends the dispense behind it: held stock is released, an unpaid
bill is cancelled and a paid one is refunded. It used to change only the queue row."""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.billing import pay_invoice
from app.api.v1.pharmacy import cancel_pharmacy_dispense, start_pharmacy_queue_item, update_pharmacy_status
from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.pharmacy_dispense import PharmacyDispenseItem, PharmacyStockReservation
from app.schemas.invoice import InvoicePayment
from app.schemas.pharmacy import PharmacyDispenseStart, PharmacyReservationRelease, PharmacyStatusUpdate
from app.services import cash_shifts
from app.services.invoice_payments import apply_payment
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pharmacy_bill, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _engine, _exec, _fetch, _run

D = Decimal


def _cancel(tenant, queue_id, user, reason="Doctor changed the prescription"):  # noqa: F811
    return _call(tenant, lambda s: update_pharmacy_status(
        queue_id, PharmacyStatusUpdate(status="cancelled", notes=reason), session=s, current_user=user))


def _one(tenant, sql, **params):  # noqa: F811
    [row] = _run(_fetch(tenant[0], sql, **params))
    return row


def _hold_stock(tenant, dispense):  # noqa: F811
    """Reserve 2 of 10 units for the dispense; returns the batch id."""
    _, facility_id, tenant_id = tenant
    rx_item = _one(tenant, "SELECT id FROM prescription_items WHERE prescription_id = :p", p=dispense.prescription_id)["id"]

    async def setup(s):
        scope = dict(tenant_id=tenant_id, facility_id=facility_id, pharmacy_location_id=dispense.pharmacy_location_id)
        now = datetime.now(timezone.utc)
        batch = InventoryBatch(medicine_id=uuid.uuid4(), batch_number=f"QC-{uuid.uuid4().hex[:6]}",
                               expiry_date=now.date() + timedelta(days=365), purchase_rate=D("5"), mrp=D("10"),
                               received_quantity=D("10"), available_quantity=D("10"), reserved_quantity=D("2"), **scope)
        item = PharmacyDispenseItem(dispense_id=dispense.id, prescription_item_id=rx_item,
                                    prescribed_name_snapshot="Test Medicine", prescribed_quantity=D("2"))
        s.add_all([batch, item])
        await s.flush()
        s.add(PharmacyStockReservation(dispense_id=dispense.id, dispense_item_id=item.id, inventory_batch_id=batch.id,
                                       quantity=D("2"), reserved_at=now, expires_at=now + timedelta(minutes=15), **scope))
        await s.commit()
        return batch.id
    return _call(tenant, setup)


def _new_order(tenant):  # noqa: F811
    """An order with no dispense in progress (an earlier attempt was cancelled)."""
    dispense, _, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, status="CANCELLED", billing_status="CANCELLED"))
    schema = tenant[0]
    _run(_exec(schema, "UPDATE pharmacy_queue SET status = 'pending' WHERE id = :i", i=queue.id))
    return queue, dispense.pharmacy_location_id


def test_cancelling_an_order_not_started_keeps_the_reason(tenant):  # noqa: F811
    queue, _ = _new_order(tenant)
    result = _cancel(tenant, queue.id, _user(tenant, "pharmacist"), "Patient will buy outside")
    assert (result.status, result.notes) == ("cancelled", "Patient will buy outside")


def test_cancelling_a_started_order_releases_stock_and_cancels_the_unpaid_bill(tenant):  # noqa: F811
    dispense, invoice, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, billing_status="PENDING"))
    batch_id = _hold_stock(tenant, dispense)
    pharmacist = _user(tenant, "pharmacist")

    assert _cancel(tenant, queue.id, pharmacist).status == "cancelled"

    row = _one(tenant, "SELECT status, cancellation_reason, cancelled_by FROM pharmacy_dispenses WHERE id = :i", i=dispense.id)
    assert row == {"status": "CANCELLED", "cancellation_reason": "Doctor changed the prescription",
                   "cancelled_by": uuid.UUID(pharmacist["sub"])}
    batch = _one(tenant, "SELECT available_quantity, reserved_quantity FROM inventory_batches WHERE id = :i", i=batch_id)
    assert batch == {"available_quantity": D("10"), "reserved_quantity": D("0")}
    bill = _one(tenant, "SELECT status, cancel_reason FROM invoices WHERE id = :i", i=invoice.id)
    assert bill == {"status": "cancelled", "cancel_reason": "Doctor changed the prescription"}


def test_the_dispense_screen_cancel_also_cancels_the_unpaid_bill(tenant):  # noqa: F811
    dispense, invoice, _ = _call(tenant, lambda s: _pharmacy_bill(s, tenant, billing_status="PENDING"))
    _call(tenant, lambda s: cancel_pharmacy_dispense(
        dispense.id, PharmacyReservationRelease(reason="Wrong patient"), facility_id=tenant[1], session=s,
        current_user=_user(tenant, "pharmacist")))
    assert _one(tenant, "SELECT status FROM invoices WHERE id = :i", i=invoice.id)["status"] == "cancelled"


def test_cancelling_a_paid_order_refunds_it_and_needs_an_open_shift(tenant):  # noqa: F811
    cashier, other = _user(tenant, "pharmacist"), _user(tenant, "pharmacist")
    _open(tenant, cashier)

    async def setup(s):
        return await _pharmacy_bill(s, tenant, paid_by_shift=await cash_shifts.require_open_shift(s, cashier))
    _, invoice, queue = _call(tenant, setup)

    with pytest.raises(HTTPException) as exc:
        _cancel(tenant, queue.id, other)
    assert exc.value.status_code == 409
    assert _one(tenant, "SELECT status FROM pharmacy_queue WHERE id = :i", i=queue.id)["status"] == "dispensing"

    _cancel(tenant, queue.id, cashier)
    assert _one(tenant, "SELECT status, refunded_amount FROM invoices WHERE id = :i", i=invoice.id) == {
        "status": "refunded", "refunded_amount": D("118.00")}


def test_a_part_paid_order_is_not_cancelled(tenant):  # noqa: F811
    cashier = _user(tenant, "pharmacist")
    _open(tenant, cashier)

    async def setup(s):
        row = await _pharmacy_bill(s, tenant, billing_status="PENDING")
        await apply_payment(s, row[1], amount=D("50"), payment_method="cash",
                            shift=await cash_shifts.require_open_shift(s, cashier))
        await s.commit()
        return row
    dispense, _, queue = _call(tenant, setup)
    with pytest.raises(HTTPException) as exc:
        _cancel(tenant, queue.id, cashier)
    assert exc.value.status_code == 409 and "credit note" in exc.value.detail
    assert _one(tenant, "SELECT status FROM pharmacy_dispenses WHERE id = :i", i=dispense.id)["status"] == "READY_FOR_BILLING"
    assert _one(tenant, "SELECT status FROM pharmacy_queue WHERE id = :i", i=queue.id)["status"] == "dispensing"


@pytest.mark.parametrize("queue_status", ["dispensed", "partially_dispensed"])
def test_a_dispensed_order_cannot_be_cancelled(tenant, queue_status):  # noqa: F811
    _, _, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, status="CONFIRMED"))
    _run(_exec(tenant[0], "UPDATE pharmacy_queue SET status = :s WHERE id = :i", s=queue_status, i=queue.id))
    with pytest.raises(HTTPException) as exc:
        _cancel(tenant, queue.id, _user(tenant, "pharmacist"))
    assert exc.value.status_code == 409
    assert _one(tenant, "SELECT status FROM pharmacy_queue WHERE id = :i", i=queue.id)["status"] == queue_status


def test_cancelling_a_started_order_needs_the_billing_cancel_permission(tenant):  # noqa: F811
    _, _, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, billing_status="PENDING"))
    with pytest.raises(HTTPException) as exc:
        _cancel(tenant, queue.id, _user(tenant, "nurse"))
    assert exc.value.status_code == 403


def test_starting_and_cancelling_at_once_never_leaves_a_live_dispense_on_a_cancelled_order(tenant):  # noqa: F811
    schema, facility_id, _ = tenant
    pharmacist = _user(tenant, "pharmacist")
    for _ in range(6):
        queue, location_id = _new_order(tenant)

        async def go(queue_id=queue.id, location_id=location_id):
            engine = _engine(schema)
            maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

            async def attempt(call):
                async with maker() as s:
                    try:
                        await call(s)
                    except HTTPException as exc:
                        assert exc.status_code in (409, 422)
            try:
                await asyncio.gather(
                    attempt(lambda s: start_pharmacy_queue_item(queue_id, PharmacyDispenseStart(
                        facility_id=facility_id, pharmacy_location_id=location_id), session=s, current_user=pharmacist)),
                    attempt(lambda s: update_pharmacy_status(queue_id, PharmacyStatusUpdate(
                        status="cancelled", notes="race"), session=s, current_user=pharmacist)))
            finally:
                await engine.dispose()
        _run(go())
        status = _one(tenant, "SELECT status FROM pharmacy_queue WHERE id = :i", i=queue.id)["status"]
        live = _one(tenant, "SELECT count(*) AS n FROM pharmacy_dispenses WHERE pharmacy_queue_id = :i"
                            " AND status NOT IN ('CANCELLED', 'EXPIRED')", i=queue.id)["n"]
        assert (status, live) in {("cancelled", 0), ("dispensing", 1)}


def test_paying_and_cancelling_at_once_never_keeps_money_for_a_cancelled_order(tenant):  # noqa: F811
    schema = tenant[0]
    pharmacist = _user(tenant, "pharmacist")
    _open(tenant, pharmacist)
    cashier = _user(tenant, "billing_officer")
    _open(tenant, cashier)
    seen = set()
    for attempt_no in range(8):
        dispense, invoice, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, billing_status="PENDING"))

        async def go(queue_id=queue.id, invoice_id=invoice.id, cancel_first=attempt_no % 2):
            engine = _engine(schema)
            maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

            async def attempt(call, delay):
                await asyncio.sleep(delay)
                async with maker() as s:
                    try:
                        await call(s)
                    except HTTPException as exc:
                        assert exc.status_code in (400, 409), exc.detail
            try:
                await asyncio.gather(
                    attempt(lambda s: pay_invoice(invoice_id, InvoicePayment(payment_method="cash"), session=s,
                                                  current_user=cashier), 0.005 * cancel_first),
                    attempt(lambda s: update_pharmacy_status(queue_id, PharmacyStatusUpdate(
                        status="cancelled", notes="race"), session=s, current_user=pharmacist), 0))
            finally:
                await engine.dispose()
        _run(go())
        bill = _one(tenant, "SELECT status, paid_amount, refunded_amount FROM invoices WHERE id = :i", i=invoice.id)
        state = _one(tenant, "SELECT status FROM pharmacy_dispenses WHERE id = :i", i=dispense.id)["status"]
        seen.add((bill["status"], state))
        if state == "CANCELLED":
            assert bill["paid_amount"] == (bill["refunded_amount"] or 0) and bill["status"] in ("cancelled", "refunded")
        else:
            assert (bill["status"], state) == ("paid", "CONFIRMED")
    assert seen
