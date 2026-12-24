"""A-29: minor procedures ordered by the doctor and billed at reception only if the patient wants them."""
import asyncio
import uuid
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import billing as billing_api
from app.api.v1 import procedure_orders as proc_api
from app.api.v1 import queue as queue_api
from app.api.v1.billing import pay_invoice
from app.api.v1.cash_shifts import open_shift
from app.api.v1.procedure_orders import (
    bill_procedure, cancel_procedure, create_procedure_order, decline_procedure, mark_procedure_done,
    pending_procedures, procedure_options, visit_procedures,
)
from app.api.v1.queue import issue_token
from app.schemas.cash_shift import ShiftOpen
from app.schemas.invoice import InvoicePayment
from app.schemas.procedure_order import ProcedureCancel, ProcedureDecline, ProcedureDone, ProcedureOrderCreate
from app.schemas.queue import QueueTokenCreate
from app.services import procedure_orders as svc
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_tariff_a13 import _general, _plan, _price, _service
from tests.test_walkins_a09 import _with_session

D = Decimal
LONG_AGO = date(2020, 1, 1)


@pytest.fixture(scope="module")
def tenant():
    schema = f"a29_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None

    for module in (queue_api, billing_api, proc_api):
        monkeypatch.setattr(module.ws_manager, "broadcast", _none)
    for module in (queue_api, billing_api):
        monkeypatch.setattr(module, "tenant_razorpay_keys", _none)
    monkeypatch.setattr(queue_api, "ensure_feature_enabled", _none)


def _user(schema, role, sub=None):
    return {"sub": str(sub or uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _visit(schema, *, rate_plan_id=None):
    """A registered visit; returns (visit_id, doctor user dict)."""
    doctor_id, doctor_user, patient_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr Proc', 'GM', 0)", d=doctor_id, u=doctor_user))
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone, rate_plan_id)"
                       " VALUES (:p, :u, 'Test', 'Procedure', 'other', '9000000029', :r)", p=patient_id,
               u=f"PR-{uuid.uuid4().hex[:8]}", r=rate_plan_id))
    payload = QueueTokenCreate(patient_id=patient_id, doctor_id=doctor_id, queue_type="registration")
    token = _call(schema, lambda s: issue_token(payload, session=s, current_user=_user(schema, "receptionist")))
    return token.visit_id, _user(schema, "doctor", doctor_user)


def _procedure(schema, price, gst="0", code=None):
    service_id = _service(schema, code or f"DRS-{uuid.uuid4().hex[:6]}")
    _run(_exec(schema, "UPDATE services SET gst_rate = :g, sac_hsn = '999312' WHERE id = :i", g=D(gst), i=service_id))
    _price(schema, service_id, _general(schema), price, start=LONG_AGO)
    return service_id


def _order(schema, visit_id, doctor, service_id, qty="1"):
    return _call(schema, lambda s: create_procedure_order(
        ProcedureOrderCreate(visit_id=visit_id, service_id=service_id, qty=D(qty), notes="left forearm"),
        session=s, current_user=doctor))


def _bill(schema, order_id, user=None):
    return _call(schema, lambda s: bill_procedure(order_id, session=s, current_user=user or _user(schema, "receptionist")))


def _done(schema, order_id, user, urgent=False, reason=None):
    return _call(schema, lambda s: mark_procedure_done(
        order_id, ProcedureDone(notes="done, no bleeding", urgent=urgent, urgent_reason=reason),
        session=s, current_user=user))


def _pending(schema, queue):
    return _call(schema, lambda s: pending_procedures(queue=queue, facility_id=None, session=s,
                                                      current_user=_user(schema, "nurse" if queue == "nurse" else "receptionist")))


def _lines(schema, visit_id):
    return _run(_fetch(schema, "SELECT l.source, l.source_ref, l.qty, l.rate, l.total, l.gst_rate, l.hsn_sac,"
                               " i.id AS invoice_id, i.status, i.total AS bill_total FROM invoice_lines l"
                               " JOIN invoices i ON i.id = l.invoice_id WHERE i.visit_id = :v"
                               " AND l.source = 'procedure'", v=visit_id))


def _pay(schema, invoice_id):
    cashier = _user(schema, "billing_officer")
    _call(schema, lambda s: open_shift(ShiftOpen(), session=s, current_user=cashier))
    _call(schema, lambda s: pay_invoice(invoice_id, InvoicePayment(payment_method="cash"), session=s,
                                        current_user=cashier))


def test_reception_bills_at_the_rate_plan_price_and_the_nurse_waits_for_payment(tenant):
    service_id = _procedure(tenant, "250.00", gst="18")
    corporate = _plan(tenant, f"CORP{uuid.uuid4().hex[:6]}")
    _price(tenant, service_id, corporate, "200.00", start=LONG_AGO)
    visit_id, doctor = _visit(tenant, rate_plan_id=corporate)

    options = _call(tenant, lambda s: procedure_options(visit_id, session=s, current_user=doctor))
    assert next(o for o in options if o["service_id"] == service_id)["price"] == D("200.00")

    order = _order(tenant, visit_id, doctor, service_id, qty="2")
    assert (order.status, order.billing_status, order.unit_price, order.qty) == ("ORDERED", "UNBILLED", D("200.00"), D("2"))
    assert _lines(tenant, visit_id) == []   # the doctor's order adds no charge
    assert order.id in [p["id"] for p in _pending(tenant, "billing")]

    nurse = _user(tenant, "nurse")
    with pytest.raises(HTTPException) as exc:   # not paid: the nurse waits
        _done(tenant, order.id, nurse)
    assert exc.value.status_code == 409 and "reception" in exc.value.detail

    billed = _bill(tenant, order.id)
    assert billed.billing_status == "BILLED" and billed.invoice_line_id
    [line] = _lines(tenant, visit_id)
    assert (line["source_ref"], line["qty"], line["rate"], line["gst_rate"], line["hsn_sac"]) == (
        str(order.id), D("2.000"), D("200.00"), D("18.00"), "999312")
    assert line["total"] == D("472.00")   # 2 × 200 + 18 % GST
    assert order.id not in [p["id"] for p in _pending(tenant, "billing")]
    with pytest.raises(HTTPException) as exc:   # billed once
        _bill(tenant, order.id)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:   # billed but not yet paid
        _done(tenant, order.id, nurse)
    assert exc.value.status_code == 409

    _pay(tenant, line["invoice_id"])
    [queued] = [p for p in _pending(tenant, "nurse") if p["id"] == order.id]
    assert queued["paid"] is True and queued["patient_name"]
    done = _done(tenant, order.id, nurse)
    assert (done.status, done.urgent) == ("DONE", False) and done.performed_by == uuid.UUID(nurse["sub"])
    assert len(_lines(tenant, visit_id)) == 1
    audit = _run(_fetch(tenant, "SELECT action FROM audit_logs WHERE resource_type = 'procedure_order'"
                                " AND resource_id = :i ORDER BY timestamp", i=str(order.id)))
    assert [a["action"] for a in audit] == ["CREATE", "UPDATE", "UPDATE"]


def test_patient_who_declines_pays_nothing(tenant):
    service_id = _procedure(tenant, "100.00")
    visit_id, doctor = _visit(tenant)
    order = _order(tenant, visit_id, doctor, service_id)
    declined = _call(tenant, lambda s: decline_procedure(order.id, ProcedureDecline(reason="patient does not want it"),
                                                         session=s, current_user=_user(tenant, "receptionist")))
    assert (declined.billing_status, declined.status) == ("DECLINED", "CANCELLED")
    assert _lines(tenant, visit_id) == []
    for fn in (lambda: _bill(tenant, order.id), lambda: _done(tenant, order.id, _user(tenant, "nurse"))):
        with pytest.raises(HTTPException) as exc:
            fn()
        assert exc.value.status_code == 409
    assert order.id not in [p["id"] for p in _pending(tenant, "nurse") + _pending(tenant, "billing")]

    # a patient who just leaves: the order stays unbilled, nothing on the bill
    left = _order(tenant, visit_id, doctor, service_id)
    assert _lines(tenant, visit_id) == [] and left.billing_status == "UNBILLED"
    listed = _call(tenant, lambda s: visit_procedures(visit_id, session=s, current_user=_user(tenant, "billing_officer")))
    assert [(o["billing_status"], o["paid"]) for o in listed] == [("DECLINED", False), ("UNBILLED", False)]


def test_urgent_procedure_is_done_first_and_billed_later(tenant):
    service_id = _procedure(tenant, "120.00")
    visit_id, doctor = _visit(tenant)
    order = _order(tenant, visit_id, doctor, service_id)
    nurse = _user(tenant, "nurse")
    with pytest.raises(HTTPException) as exc:   # urgent needs a reason
        _done(tenant, order.id, nurse, urgent=True, reason=" ")
    assert exc.value.status_code == 422
    done = _done(tenant, order.id, nurse, urgent=True, reason="active bleeding")
    assert (done.status, done.billing_status, done.urgent, done.urgent_reason) == (
        "DONE", "UNBILLED", True, "active bleeding")
    assert _lines(tenant, visit_id) == []
    assert order.id in [p["id"] for p in _pending(tenant, "billing")]   # reception still sees it
    with pytest.raises(HTTPException) as exc:   # done: cannot be declined, it is billed later
        _call(tenant, lambda s: decline_procedure(order.id, ProcedureDecline(reason="left without paying"),
                                                  session=s, current_user=_user(tenant, "receptionist")))
    assert exc.value.status_code == 409
    assert _bill(tenant, order.id).billing_status == "BILLED"
    assert len(_lines(tenant, visit_id)) == 1


def test_cancel_rules(tenant):
    service_id = _procedure(tenant, "90.00")
    visit_id, doctor = _visit(tenant)
    with pytest.raises(Exception):
        ProcedureCancel(reason="")
    order = _order(tenant, visit_id, doctor, service_id)
    _bill(tenant, order.id)
    with pytest.raises(HTTPException) as exc:   # on the bill: a credit note first
        _call(tenant, lambda s: cancel_procedure(order.id, ProcedureCancel(reason="not needed"), session=s,
                                                 current_user=_user(tenant, "nurse")))
    assert exc.value.status_code == 409
    other = _order(tenant, visit_id, doctor, service_id)
    cancelled = _call(tenant, lambda s: cancel_procedure(other.id, ProcedureCancel(reason="doctor changed plan"),
                                                         session=s, current_user=doctor))
    assert cancelled.status == "CANCELLED"
    with pytest.raises(HTTPException) as exc:
        _bill(tenant, other.id)
    assert exc.value.status_code == 409


def test_only_priced_active_procedures_by_the_assigned_doctor(tenant):
    visit_id, doctor = _visit(tenant)
    unpriced = _service(tenant, f"NOP-{uuid.uuid4().hex[:6]}")
    package = _service(tenant, f"PKG-{uuid.uuid4().hex[:6]}", category="package")
    priced = _procedure(tenant, "80.00")
    for service_id in (unpriced, package, uuid.uuid4()):
        with pytest.raises(HTTPException) as exc:
            _order(tenant, visit_id, doctor, service_id)
        assert exc.value.status_code == 422
    _run(_exec(tenant, "UPDATE services SET is_active = false WHERE id = :i", i=priced))
    with pytest.raises(HTTPException) as exc:
        _order(tenant, visit_id, doctor, priced)
    assert exc.value.status_code == 422
    _run(_exec(tenant, "UPDATE services SET is_active = true WHERE id = :i", i=priced))

    other_visit, other_doctor = _visit(tenant)
    with pytest.raises(HTTPException) as exc:   # another doctor's patient
        _order(tenant, visit_id, other_doctor, priced)
    assert exc.value.status_code == 403
    order = _order(tenant, visit_id, doctor, priced)
    with pytest.raises(HTTPException) as exc:
        _done(tenant, order.id, other_doctor, urgent=True, reason="x")
    assert exc.value.status_code == 403

    _run(_exec(tenant, "UPDATE visits SET status = 'CANCELLED' WHERE id = :v", v=other_visit))
    with pytest.raises(HTTPException) as exc:
        _order(tenant, other_visit, other_doctor, priced)
    assert exc.value.status_code == 409


def test_billing_after_the_bill_is_paid_reopens_the_balance(tenant):
    first, second = _procedure(tenant, "50.00"), _procedure(tenant, "150.00")
    visit_id, doctor = _visit(tenant)
    a = _order(tenant, visit_id, doctor, first)
    _bill(tenant, a.id)
    [line] = _lines(tenant, visit_id)
    _pay(tenant, line["invoice_id"])
    b = _order(tenant, visit_id, doctor, second)
    _bill(tenant, b.id)
    [row] = _run(_fetch(tenant, "SELECT status, total, paid_amount FROM invoices WHERE id = :i", i=line["invoice_id"]))
    assert (row["total"], row["paid_amount"]) == (D("200.00"), D("50.00")) and row["status"] != "paid"


def test_concurrent_billing_adds_the_line_once(tenant):
    """Two receptionists billing the same order at once: one line."""
    service_id = _procedure(tenant, "300.00")
    for _ in range(3):
        visit_id, doctor = _visit(tenant)
        order = _order(tenant, visit_id, doctor, service_id)

        async def go():
            engine = _engine(tenant)
            maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

            async def bill(user):
                async with maker() as s:
                    try:
                        await bill_procedure(order.id, session=s, current_user=user)
                        return "billed"
                    except HTTPException as exc:
                        return exc.status_code
            try:
                return await asyncio.gather(bill(_user(tenant, "receptionist")), bill(_user(tenant, "receptionist")))
            finally:
                await engine.dispose()

        assert sorted(map(str, _run(go()))) == ["409", "billed"]
        assert len(_lines(tenant, visit_id)) == 1


def test_migration_is_reversible():
    schema = f"a29m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0122")
        assert _run(_fetch(schema, "SELECT to_regclass('procedure_orders') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
