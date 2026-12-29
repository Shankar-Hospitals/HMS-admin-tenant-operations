"""HMS-R006 and HMS-R007: medicine is marked as dispensed only by dispensing it, and the patient's route follows what
pharmacy, lab and billing do, in the same transaction."""
import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import integrations as integrations_api
from app.api.v1 import lab as lab_api
from app.api.v1.billing import cancel_invoice
from app.api.v1.lab import enter_lab_results, reject_lab_order, update_lab_order_status, verify_lab_results
from app.api.v1.pharmacy import (
    cancel_pharmacy_dispense, confirm_pharmacy_dispense, start_pharmacy_queue_item, update_pharmacy_status,
    verify_pharmacy_payment,
)
from app.api.v1.routing import complete_route_step
from app.models.public.tenant_integration import TenantProviderConnection, TenantProviderWebhookRoute
from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.invoice import Invoice
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.patient_route import PatientRoute, PatientRouteStep
from app.models.tenant.pharmacy_dispense import PharmacyDispenseAllocation, PharmacyDispenseItem, PharmacyStockReservation
from app.models.tenant.prescription import PrescriptionItem
from app.models.tenant.visit import Visit
from app.schemas.invoice import RefundCreate
from app.schemas.lab import LabReject, LabResultCreate
from app.schemas.pharmacy import PharmacyDispenseConfirm, PharmacyDispenseStart, PharmacyReservationRelease, PharmacyStatusUpdate
from app.services.invoice_lines import LineInput, add_lines
from app.services.patient_routing import expire_steps, present_step
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pay, _pharmacy_bill, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _engine, _exec, _fetch, _run

D = Decimal


@pytest.fixture(autouse=True)
def _quiet_lab(monkeypatch):
    async def _none(*_a, **_k):
        return None
    monkeypatch.setattr(lab_api.ws_manager, "broadcast", _none)


def _one(tenant, sql, **params):  # noqa: F811
    [row] = _run(_fetch(tenant[0], sql, **params))
    return row


def _dispensable(tenant, *, billing_status="PENDING", quantity="10"):  # noqa: F811
    """A billed order with 2 units reserved and allocated, ready to be paid and given out."""
    _, facility_id, tenant_id = tenant

    async def setup(s):
        dispense, invoice, queue = await _pharmacy_bill(s, tenant, billing_status=billing_status)
        scope = dict(tenant_id=tenant_id, facility_id=facility_id, pharmacy_location_id=dispense.pharmacy_location_id)
        now = datetime.now(timezone.utc)
        batch = InventoryBatch(medicine_id=uuid.uuid4(), batch_number=f"R6-{uuid.uuid4().hex[:6]}", mrp=D("10"),
                               expiry_date=now.date() + timedelta(days=365), purchase_rate=D("5"),
                               received_quantity=D("10"), available_quantity=D(quantity), reserved_quantity=D("2"), **scope)
        rx_item = await s.scalar(select(PrescriptionItem.id).where(PrescriptionItem.prescription_id == dispense.prescription_id))
        item = PharmacyDispenseItem(dispense_id=dispense.id, prescription_item_id=rx_item, prescribed_quantity=D("2"),
                                    prescribed_name_snapshot="Test Medicine", internal_confirmed_quantity=D("2"))
        s.add_all([batch, item])
        await s.flush()
        s.add(PharmacyStockReservation(dispense_id=dispense.id, dispense_item_id=item.id, inventory_batch_id=batch.id,
                                       quantity=D("2"), reserved_at=now, expires_at=now + timedelta(minutes=15), **scope))
        s.add(PharmacyDispenseAllocation(dispense_item_id=item.id, inventory_batch_id=batch.id, allocated_quantity=D("2"),
                                         confirmed_dispensed_quantity=D("2"), status="RESERVED", **scope))
        await s.commit()
        return SimpleNamespace(dispense=dispense, invoice=invoice, queue=queue, batch=batch.id, visit=dispense.visit_id,
                               location=dispense.pharmacy_location_id)
    return _call(tenant, setup)


def _route(tenant, visit_id, destination, source_id, *, status="PRESENTED", ids=None):  # noqa: F811
    async def go(s):
        visit = await s.get(Visit, visit_id)
        route = PatientRoute(id=uuid.uuid4(), visit_id=visit.id, patient_id=visit.patient_id, uhid=visit.uhid,
                             facility_id=visit.facility_id, status="IN_PROGRESS", version=1)
        s.add(route)
        await s.flush()
        step = PatientRouteStep(id=uuid.uuid4(), route_id=route.id, visit_id=visit.id, destination=destination,
                                source_record_id=source_id, source_record_ids=[str(i) for i in ids] if ids else None,
                                status=status, presentation_deadline_at=datetime.now(timezone.utc) - timedelta(minutes=1))
        s.add(step)
        await s.commit()
        return step.id
    return _call(tenant, go)


def _step(tenant, step_id):  # noqa: F811
    return _one(tenant, "SELECT s.status, s.late_presentation, s.presented_at, s.completed_at, s.outcome_reason, r.status AS route"
                        " FROM patient_route_steps s JOIN patient_routes r ON r.id = s.route_id WHERE s.id = :i", i=step_id)


def _state(tenant, step_id):  # noqa: F811
    return _step(tenant, step_id)["status"]


def _stock(tenant, order):  # noqa: F811
    batch = _one(tenant, "SELECT available_quantity AS a, reserved_quantity AS r FROM inventory_batches WHERE id = :i", i=order.batch)
    ledger = _one(tenant, "SELECT COALESCE(sum(quantity), 0) AS q FROM stock_transactions WHERE inventory_batch_id = :i", i=order.batch)["q"]
    return batch["a"], batch["r"], ledger


def _set_status(tenant, queue_id, status):  # noqa: F811
    return _call(tenant, lambda s: update_pharmacy_status(queue_id, PharmacyStatusUpdate(status=status), session=s,
                                                          current_user=_user(tenant, "pharmacist")))


# ── R006: no shortcut to "dispensed" ─────────────────────────────────────────

@pytest.mark.parametrize("status", ["dispensed", "partially_dispensed"])
def test_an_order_is_not_marked_dispensed_by_hand(tenant, status):  # noqa: F811
    order = _dispensable(tenant)
    with pytest.raises(HTTPException) as exc:
        _set_status(tenant, order.queue.id, status)
    assert exc.value.status_code == 409
    assert _one(tenant, "SELECT status FROM pharmacy_queue WHERE id = :i", i=order.queue.id)["status"] == "dispensing"
    assert _stock(tenant, order) == (D("10"), D("2"), D("0"))


@pytest.mark.parametrize("status", ["pending", "called", "dispensing", "out_of_stock"])
def test_other_statuses_still_work_but_never_undo_a_dispensed_order(tenant, status):  # noqa: F811
    order = _dispensable(tenant)
    assert _set_status(tenant, order.queue.id, status).status == status
    _run(_exec(tenant[0], "UPDATE pharmacy_queue SET status = 'dispensed' WHERE id = :i", i=order.queue.id))
    with pytest.raises(HTTPException) as exc:
        _set_status(tenant, order.queue.id, status)
    assert exc.value.status_code == 409


def _razorpay(monkeypatch, payment_id):
    from app.api.v1 import pharmacy as pharmacy_api

    async def keys(*_a, **_k):
        return SimpleNamespace(key_id="k", key_secret="s")
    monkeypatch.setattr(pharmacy_api, "tenant_razorpay_keys", keys)
    monkeypatch.setattr(pharmacy_api, "fetch_order_payments", lambda **_k: {"id": payment_id, "method": "upi"})


def _verify_payment(tenant, order):  # noqa: F811
    return _call(tenant, lambda s: verify_pharmacy_payment(order.queue.id, session=s, current_user=_user(tenant, "pharmacist")))


def test_an_online_payment_dispenses_from_stock(tenant, monkeypatch):  # noqa: F811
    order = _dispensable(tenant)
    step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id)
    _run(_exec(tenant[0], "UPDATE invoices SET razorpay_order_id = :o WHERE id = :i", o=f"order_{order.queue.id.hex[:10]}", i=order.invoice.id))
    _razorpay(monkeypatch, f"pay_{uuid.uuid4().hex[:10]}")
    assert _verify_payment(tenant, order) == {"success": True, "status": "dispensed"}
    assert _stock(tenant, order) == (D("8"), D("0"), D("-2"))
    assert _state(tenant, step) == "COMPLETED"
    assert _verify_payment(tenant, order)["success"] and _stock(tenant, order) == (D("8"), D("0"), D("-2"))   # a retry takes nothing more


def test_an_online_payment_is_kept_when_the_stock_cannot_be_taken(tenant, monkeypatch):  # noqa: F811
    order = _dispensable(tenant)
    _run(_exec(tenant[0], "UPDATE invoices SET razorpay_order_id = :o WHERE id = :i", o=f"order_{order.queue.id.hex[:10]}", i=order.invoice.id))
    _run(_exec(tenant[0], "UPDATE inventory_batches SET expiry_date = CURRENT_DATE - 1 WHERE id = :i", i=order.batch))
    _razorpay(monkeypatch, f"pay_{uuid.uuid4().hex[:10]}")
    with pytest.raises(HTTPException) as exc:
        _verify_payment(tenant, order)
    assert exc.value.status_code == 409 and "expired" in exc.value.detail
    assert _one(tenant, "SELECT status FROM invoices WHERE id = :i", i=order.invoice.id)["status"] == "paid"
    assert _one(tenant, "SELECT status FROM pharmacy_queue WHERE id = :i", i=order.queue.id)["status"] == "dispensing"


def test_paying_an_order_at_the_billing_counter_dispenses_it(tenant):  # noqa: F811
    order = _dispensable(tenant)
    step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id)
    cashier = _user(tenant)
    _open(tenant, cashier)
    _pay(tenant, order.invoice.id, cashier)
    assert _stock(tenant, order) == (D("8"), D("0"), D("-2")) and _state(tenant, step) == "COMPLETED"


@pytest.mark.parametrize("usable", [True, False])
def test_the_razorpay_webhook_records_the_payment_and_dispenses_when_it_can(tenant, monkeypatch, usable):  # noqa: F811
    order = _dispensable(tenant)
    order_id, payment_id, endpoint = f"order_{uuid.uuid4().hex[:10]}", f"pay_{uuid.uuid4().hex[:10]}", f"ep_{uuid.uuid4().hex[:12]}"
    _run(_exec(tenant[0], "UPDATE invoices SET razorpay_order_id = :o WHERE id = :i", o=order_id, i=order.invoice.id))
    if not usable:
        _run(_exec(tenant[0], "UPDATE inventory_batches SET expiry_date = CURRENT_DATE - 1 WHERE id = :i", i=order.batch))
    _run(_exec(tenant[0], "DELETE FROM public.tenant_provider_connections WHERE tenant_id = :t", t=tenant[2]))

    async def connect(s):
        connection = TenantProviderConnection(tenant_id=tenant[2], provider="razorpay", capability="payment", environment="LIVE",
                                              status="LIVE", endpoint_id=endpoint)
        s.add(connection)
        await s.flush()
        s.add(TenantProviderWebhookRoute(tenant_id=tenant[2], connection_id=connection.id, provider="razorpay", capability="payment", environment="LIVE"))
        await s.commit()
    _call(tenant, connect)

    async def credentials(**_k):
        return None, {"webhook_secret": "x"}, None
    monkeypatch.setattr(integrations_api, "get_razorpay_credentials", credentials)
    monkeypatch.setattr(integrations_api, "verify_webhook_signature", lambda *_a: True)
    body = json.dumps({"event": "payment.captured", "payload": {"payment": {"entity": {
        "id": payment_id, "order_id": order_id, "amount": 11800, "currency": "INR", "status": "captured", "method": "upi"}}}}).encode()

    async def deliver():
        from app.db.engine import _TenantSession
        engine = _engine(tenant[0])
        monkeypatch.setattr(integrations_api, "AsyncSessionLocal", async_sessionmaker(engine, expire_on_commit=False, class_=_TenantSession))

        async def read():
            return body
        try:
            request = SimpleNamespace(body=read, headers={"X-Razorpay-Signature": "x"})
            return [await integrations_api.razorpay_webhook(endpoint, request) for _ in range(2)]
        finally:
            await engine.dispose()
    assert [r["status"] for r in _run(deliver())] == ["processed", "idempotent"]
    assert _one(tenant, "SELECT status, paid_amount FROM invoices WHERE id = :i", i=order.invoice.id) == {"status": "paid", "paid_amount": D("118.00")}
    queue = _one(tenant, "SELECT status FROM pharmacy_queue WHERE id = :i", i=order.queue.id)["status"]
    assert (queue, _stock(tenant, order)[0]) == (("dispensed", D("8")) if usable else ("dispensing", D("10")))


# ── R007: pharmacy ───────────────────────────────────────────────────────────

def _start(tenant, order):  # noqa: F811
    return _call(tenant, lambda s: start_pharmacy_queue_item(order.queue.id, PharmacyDispenseStart(
        facility_id=tenant[1], pharmacy_location_id=order.location), session=s, current_user=_user(tenant, "pharmacist")))


def _not_started(tenant):  # noqa: F811
    order = _dispensable(tenant)
    _run(_exec(tenant[0], "UPDATE pharmacy_dispenses SET status = 'CANCELLED' WHERE id = :i", i=order.dispense.id))
    _run(_exec(tenant[0], "UPDATE pharmacy_queue SET status = 'pending' WHERE id = :i", i=order.queue.id))
    return order


def test_starting_and_confirming_dispensing_moves_the_step(tenant):  # noqa: F811
    order = _not_started(tenant)
    step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id)
    _start(tenant, order)
    assert _state(tenant, step) == "IN_SERVICE"

    paid = _dispensable(tenant, billing_status="AUTHORIZED")
    paid_step = _route(tenant, paid.visit, "PHARMACY", paid.dispense.prescription_id, status="IN_SERVICE")
    _run(_exec(tenant[0], "UPDATE invoices SET status = 'paid', paid_amount = total WHERE id = :i", i=paid.invoice.id))

    def confirm():
        return _call(tenant, lambda s: confirm_pharmacy_dispense(
            paid.dispense.id, PharmacyDispenseConfirm(billing_authorized=True), facility_id=tenant[1], session=s,
            current_user=_user(tenant, "pharmacist")))
    confirm()
    confirm()   # a retry
    row = _step(tenant, paid_step)
    assert (row["status"], row["route"]) == ("COMPLETED", "COMPLETED") and row["completed_at"] is not None
    events = _run(_fetch(tenant[0], "SELECT new_state, actor_user_id FROM patient_route_events WHERE step_id = :i", i=paid_step))
    assert [e["new_state"] for e in events] == ["COMPLETED"] and events[0]["actor_user_id"] is not None


def test_a_failed_dispensing_leaves_the_step_as_it_was(tenant):  # noqa: F811
    order = _dispensable(tenant)      # not paid
    step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id, status="IN_SERVICE")
    with pytest.raises(HTTPException):
        _call(tenant, lambda s: confirm_pharmacy_dispense(
            order.dispense.id, PharmacyDispenseConfirm(billing_authorized=True), facility_id=tenant[1], session=s,
            current_user=_user(tenant, "pharmacist")))
    assert _state(tenant, step) == "IN_SERVICE"


def test_an_order_given_in_part_is_not_complete(tenant):  # noqa: F811
    from app.models.tenant.pharmacy_queue import PharmacyQueue
    from app.services.patient_routing import follow_pharmacy
    order = _dispensable(tenant)
    step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id)

    async def part(s):
        queue = await s.get(PharmacyQueue, order.queue.id)
        queue.status = "partially_dispensed"
        await follow_pharmacy(s, queue)
        await s.commit()
    _call(tenant, part)
    assert _state(tenant, step) == "IN_SERVICE"


@pytest.mark.parametrize("started", [True, False])
def test_a_cancelled_order_cancels_the_step(tenant, started):  # noqa: F811
    order = _dispensable(tenant) if started else _not_started(tenant)
    step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id)
    if started:
        _call(tenant, lambda s: cancel_pharmacy_dispense(order.dispense.id, PharmacyReservationRelease(reason="Wrong patient"),
                                                         facility_id=tenant[1], session=s, current_user=_user(tenant, "pharmacist")))
    else:
        _set_status(tenant, order.queue.id, "cancelled")
    row = _step(tenant, step)
    assert (row["status"], row["route"]) == ("CANCELLED", "TERMINAL") and row["outcome_reason"]


def test_a_patient_who_comes_after_the_time_limit_is_recorded_as_late(tenant):  # noqa: F811
    order = _not_started(tenant)
    step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id, status="NOT_PRESENTED")
    _start(tenant, order)
    row = _step(tenant, step)
    assert row["status"] == "IN_SERVICE" and row["late_presentation"] and row["presented_at"] is not None
    events = _run(_fetch(tenant[0], "SELECT new_state FROM patient_route_events WHERE step_id = :i", i=step))
    assert {e["new_state"] for e in events} == {"PRESENTED_LATE", "IN_SERVICE"}


# ── R007: lab ────────────────────────────────────────────────────────────────

def _lab_orders(tenant, count=1):  # noqa: F811
    async def go(s):
        order = await _pharmacy_bill(s, tenant)
        visit = await s.get(Visit, order[0].visit_id)
        rows = [LabOrder(id=uuid.uuid4(), visit_id=visit.id, facility_id=visit.facility_id, uhid=visit.uhid, status="sample_pending",
                         tests=[{"test_name": "CBC", "price": 0}]) for _ in range(count)]
        s.add_all(rows)
        await s.commit()
        return visit.id, [row.id for row in rows]
    return _call(tenant, go)


def _lab(tenant, order_id, action):  # noqa: F811
    common = dict(current_user=_user(tenant, "lab_technician"), facility_id=tenant[1])
    calls = {
        "result": lambda s: enter_lab_results(order_id, LabResultCreate(results={"CBC": "ok"}), session=s, **common),
        "verify": lambda s: verify_lab_results(order_id, None, session=s, **common),
        "reject": lambda s: reject_lab_order(order_id, LabReject(reason="Clotted"), session=s, **common),
    }
    return _call(tenant, calls.get(action) or (lambda s: update_lab_order_status(order_id, action, session=s, **common)))


def test_the_lab_step_follows_every_order_and_a_rejected_sample_keeps_it_open(tenant):  # noqa: F811
    visit, (first, second) = _lab_orders(tenant, 2)
    step = _route(tenant, visit, "LAB", first, ids=[first, second])
    _lab(tenant, first, "sample_collected")
    assert _state(tenant, step) == "IN_SERVICE"
    _lab(tenant, first, "reject")
    assert _state(tenant, step) == "IN_SERVICE"      # the sample is taken again
    for action in ("sample_pending", "sample_collected", "processing", "result", "verify"):
        _lab(tenant, first, action)
    assert _state(tenant, step) == "IN_SERVICE"      # the second order is still open
    for action in ("sample_collected", "processing", "result", "verify"):
        assert _state(tenant, step) == "IN_SERVICE"
        _lab(tenant, second, action)
    assert _state(tenant, step) == "COMPLETED"
    _lab(tenant, first, "completed")
    assert _state(tenant, step) == "COMPLETED"


# ── R007: billing ────────────────────────────────────────────────────────────

def _visit_bill(tenant):  # noqa: F811
    async def go(s):
        order = await _pharmacy_bill(s, tenant)
        bill = Invoice(id=uuid.uuid4(), visit_id=order[0].visit_id, uhid=order[1].uhid, line_items=[], subtotal=D(0), discount=D(0), tax=D(0),
                       total=D(0), paid_amount=D(0), source="visit", status="draft")
        s.add(bill)
        await s.flush()
        await add_lines(s, bill, [LineInput(description="Procedure", rate=D("300"))])
        await s.commit()
        return bill
    return _call(tenant, go)


def test_the_billing_step_follows_payments_and_new_charges(tenant):  # noqa: F811
    bill = _visit_bill(tenant)
    step = _route(tenant, bill.visit_id, "BILLING", bill.id, status="NOT_PRESENTED")
    cashier = _user(tenant)
    _open(tenant, cashier)
    _pay(tenant, bill.id, cashier, amount=D("100"))
    row = _step(tenant, step)
    assert row["status"] == "IN_SERVICE" and row["late_presentation"]
    _pay(tenant, bill.id, cashier)
    assert _step(tenant, step)["route"] == "COMPLETED"

    async def charge(s):
        await add_lines(s, await s.get(Invoice, bill.id), [LineInput(description="Dressing", rate=D("50"))])
        await s.commit()
    _call(tenant, charge)
    row = _step(tenant, step)
    assert (row["status"], row["completed_at"], row["route"]) == ("IN_SERVICE", None, "IN_PROGRESS")


def test_a_cancelled_bill_cancels_the_step(tenant):  # noqa: F811
    bill = _visit_bill(tenant)
    step = _route(tenant, bill.visit_id, "BILLING", bill.id)
    _call(tenant, lambda s: cancel_invoice(bill.id, RefundCreate(reason="Charged twice"), session=s,
                                           current_user=_user(tenant, "hospital_admin")))
    assert _state(tenant, step) == "CANCELLED"


# ── R007: no completion by hand, and races ───────────────────────────────────

@pytest.mark.parametrize("destination,role", [("PHARMACY", "pharmacist"), ("LAB", "lab_technician"), ("BILLING", "billing_officer")])
def test_a_departments_step_is_not_completed_by_hand(tenant, destination, role):  # noqa: F811
    order = _dispensable(tenant)
    step = _route(tenant, order.visit, destination, order.dispense.prescription_id, status="IN_SERVICE")
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: complete_route_step(step, session=s, current_user=_user(tenant, role)))
    assert exc.value.status_code == 409 and _state(tenant, step) == "IN_SERVICE"


def _together(tenant, *calls):  # noqa: F811
    async def go():
        engine = _engine(tenant[0])
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def attempt(call):
            async with maker() as s:
                await call(s)
        try:
            await asyncio.wait_for(asyncio.gather(*(attempt(c) for c in calls)), 30)
        finally:
            await engine.dispose()
    _run(go())


def test_arrival_expiry_and_dispensing_at_the_same_moment_end_in_service(tenant):  # noqa: F811
    nurse, admin, pharmacist = (_user(tenant, r) for r in ("nurse", "hospital_admin", "pharmacist"))
    for _ in range(8):
        order = _not_started(tenant)
        step = _route(tenant, order.visit, "PHARMACY", order.dispense.prescription_id, status="AWAITING_PATIENT")

        async def expire(s):
            await expire_steps(s, admin, facility_id=tenant[1])
            await s.commit()

        async def arrive(s, step=step):
            await present_step(s, step, nurse, channel="RECEPTION")
            await s.commit()

        async def start(s, order=order):
            await start_pharmacy_queue_item(order.queue.id, PharmacyDispenseStart(
                facility_id=tenant[1], pharmacy_location_id=order.location), session=s, current_user=pharmacist)
        _together(tenant, expire, arrive, start)
        assert _state(tenant, step) == "IN_SERVICE"


def test_two_lab_orders_verified_together_complete_the_step(tenant):  # noqa: F811
    tech = _user(tenant, "lab_technician")
    for _ in range(4):
        visit, orders = _lab_orders(tenant, 2)
        for order_id in orders:
            for action in ("sample_collected", "processing", "result"):
                _lab(tenant, order_id, action)
        step = _route(tenant, visit, "LAB", orders[0], ids=orders, status="IN_SERVICE")
        _together(tenant, *(lambda s, i=i: verify_lab_results(i, None, session=s, current_user=tech, facility_id=tenant[1]) for i in orders))
        assert _state(tenant, step) == "COMPLETED"
