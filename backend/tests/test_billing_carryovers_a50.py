"""A-50: billing and register carry-overs from A-14..A-21.

Refunds netted from cash-shift totals, pharmacy refunds through credit notes, one ``invoice.paid`` per bill (one
payment at a time), and no invoice for an online pharmacy bill at a hospital without Razorpay. The register part
(returns in the Schedule H/H1/X register) is in ``test_schedule_register_returns_a50.py``.
"""
import asyncio
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import billing as billing_api
from app.api.v1 import pharmacy as pharmacy_api
from app.api.v1 import queue as queue_api
from app.api.v1.billing import create_credit_note, pay_invoice, refund_invoice
from app.api.v1.cash_shifts import close_shift, day_end, my_current_shift, open_shift
from app.api.v1.pharmacy import bill_pharmacy_dispense, cancel_pharmacy_dispense
from app.api.v1.queue import issue_token
from app.models.tenant.invoice import Invoice, InvoiceLine
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_dispense import PharmacyDispense
from app.models.tenant.pharmacy_location import PharmacyLocation
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.prescription import Prescription, PrescriptionItem
from app.models.tenant.visit import Visit
from app.schemas.cash_shift import ShiftClose, ShiftOpen
from app.schemas.invoice import CreditNoteCreate, InvoicePayment, PharmacyBillCreate, PharmacyLineItem, RefundCreate
from app.schemas.pharmacy import PharmacyReservationRelease
from app.schemas.queue import QueueTokenCreate
from app.services import cash_shifts
from app.services.billing_controls import issue_credit_note, refund_channel
from app.services.invoice_payments import apply_payment
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

D = Decimal


@pytest.fixture(scope="module")
def tenant():
    schema = f"a50_{uuid.uuid4().hex[:8]}"
    tenant_id = _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        yield schema, fac["id"], tenant_id
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _no_gateway(monkeypatch):
    async def _none(*_a, **_k):
        return None

    for module in (queue_api, billing_api, pharmacy_api):
        monkeypatch.setattr(module, "tenant_razorpay_keys", _none)
        monkeypatch.setattr(module.ws_manager, "broadcast", _none)
    monkeypatch.setattr(queue_api, "ensure_feature_enabled", _none)
    monkeypatch.setattr(pharmacy_api, "ensure_feature_enabled", _none)


def _user(tenant, role="billing_officer"):
    schema, facility_id, tenant_id = tenant
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "tenant_id": str(tenant_id),
            "timezone": "Asia/Kolkata", "facility_id": str(facility_id)}


def _call(tenant, fn):
    return _run(_with_session(tenant[0], fn))


def _bill(tenant, fee):
    schema = tenant[0]
    doctor_id, patient_id = uuid.uuid4(), uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr Refund', 'GM', :f)", d=doctor_id, u=uuid.uuid4(), f=fee))
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Refund', 'male', '9000000050')", p=patient_id,
               u=f"RF-{uuid.uuid4().hex[:8]}"))
    payload = QueueTokenCreate(patient_id=patient_id, doctor_id=doctor_id, queue_type="registration")
    token = _call(tenant, lambda s: issue_token(payload, session=s, current_user=_user(tenant, "receptionist")))
    [row] = _run(_fetch(schema, "SELECT id FROM invoices WHERE visit_id = :v", v=token.visit_id))
    return row["id"]


def _pay(tenant, invoice_id, user, method="cash", amount=None):
    return _call(tenant, lambda s: pay_invoice(invoice_id, InvoicePayment(payment_method=method, amount=amount),
                                               session=s, current_user=user))


def _open(tenant, user, opening_float=0):
    return _call(tenant, lambda s: open_shift(ShiftOpen(opening_float=D(opening_float)), session=s, current_user=user))


def _gateway_paid_bill(tenant, fee):
    """A bill paid online (Razorpay webhook path: gateway payment, no shift)."""
    invoice_id = _bill(tenant, fee)

    async def pay(s):
        invoice = await s.get(Invoice, invoice_id)
        await apply_payment(s, invoice, amount=invoice.balance, payment_method="upi",
                            transaction_reference=f"pay_{uuid.uuid4().hex[:12]}", gateway="razorpay")
        await s.commit()
    _call(tenant, pay)
    return invoice_id


# ── refunds and cash shifts ───────────────────────────────────────────────────

def test_counter_refund_is_netted_from_shift_close(tenant):
    cashier = _user(tenant)
    shift = _open(tenant, cashier, 1000)
    paid, refunded = _bill(tenant, 500), _bill(tenant, 300)
    _pay(tenant, paid, cashier, "cash")
    _pay(tenant, refunded, cashier, "upi")
    _call(tenant, lambda s: refund_invoice(refunded, RefundCreate(reason="duplicate visit"), session=s, _=cashier))

    [refund] = _run(_fetch(tenant[0], "SELECT amount, payment_method, shift_id, refunded_by, credit_note_id"
                                      " FROM refunds WHERE invoice_id = :i", i=refunded))
    assert (refund["amount"], refund["payment_method"], refund["shift_id"]) == (D("300.00"), "upi", shift["id"])
    assert str(refund["refunded_by"]) == cashier["sub"] and refund["credit_note_id"] is not None

    current = _call(tenant, lambda s: my_current_shift(session=s, current_user=cashier))
    assert current["collections"] == {"cash": "500.00", "upi": "300.00"}
    assert current["refunds"] == {"upi": "300.00"} and current["refunded_total"] == D("300.00")

    # expected = collections − refunds (+ float for cash): the drawer reconciles with no variance
    closed = _call(tenant, lambda s: close_shift(shift["id"], ShiftClose(counted={"cash": D("1500"), "upi": D("0")}),
                                                 session=s, current_user=cashier))
    assert closed["system_totals"] == {"cash": "1500.00", "upi": "0.00"}
    assert closed["total_variance"] == D("0.00")

    report = _call(tenant, lambda s: day_end(day=None, facility_id=None, session=s,
                                             current_user=_user(tenant, "hospital_admin")))
    row = next(r for r in report["shifts"] if r["id"] == shift["id"])
    assert row["refunds"] == {"upi": "300.00"} and row["refunded_total"] == D("300.00")
    assert report["net_total"] == report["collections_total"] - report["refunds_total"]


def test_partial_credit_note_with_named_mode_is_netted_from_that_mode(tenant):
    cashier = _user(tenant)
    shift = _open(tenant, cashier)
    invoice_id = _bill(tenant, 400)
    _pay(tenant, invoice_id, cashier, "card")
    [line] = _run(_fetch(tenant[0], "SELECT id FROM invoice_lines WHERE invoice_id = :i", i=invoice_id))
    _call(tenant, lambda s: create_credit_note(invoice_id, CreditNoteCreate(
        reason="part refund", refund_method="cash", lines=[{"invoice_line_id": line["id"], "amount": D("150")}]),
        session=s, current_user=cashier))
    closed = _call(tenant, lambda s: close_shift(shift["id"], ShiftClose(counted={"card": D("400"), "cash": D("0")},
                                                                         remarks="cash refund from the float"),
                                                 session=s, current_user=cashier))
    assert closed["system_totals"] == {"card": "400.00", "cash": "-150.00"}


def test_counter_refund_needs_an_open_shift_gateway_refund_does_not(tenant):
    cashier, officer = _user(tenant), _user(tenant)
    _open(tenant, cashier)
    counter_paid = _bill(tenant, 200)
    _pay(tenant, counter_paid, cashier, "cash")
    with pytest.raises(HTTPException) as exc:  # the officer has no open shift
        _call(tenant, lambda s: refund_invoice(counter_paid, RefundCreate(reason="no shift"), session=s, _=officer))
    assert exc.value.status_code == 409
    assert _run(_fetch(tenant[0], "SELECT count(*) AS n FROM refunds WHERE invoice_id = :i", i=counter_paid))[0]["n"] == 0

    online_paid = _gateway_paid_bill(tenant, 250)
    _call(tenant, lambda s: refund_invoice(online_paid, RefundCreate(reason="gateway"), session=s, _=officer))
    [refund] = _run(_fetch(tenant[0], "SELECT payment_method, shift_id FROM refunds WHERE invoice_id = :i",
                           i=online_paid))
    assert refund == {"payment_method": "razorpay", "shift_id": None}


def test_refund_channel_follows_the_latest_payment(tenant):
    cashier = _user(tenant)
    _open(tenant, cashier)
    mixed = _bill(tenant, 500)
    _pay(tenant, mixed, cashier, "cash", 200)
    _pay(tenant, mixed, cashier, "card")

    async def channel(s, invoice_id, method=None):
        return await refund_channel(s, await s.get(Invoice, invoice_id), method)
    got = _call(tenant, lambda s: channel(s, mixed))
    assert (got.payment_method, got.at_counter) == ("card", True)
    got = _call(tenant, lambda s: channel(s, mixed, "razorpay"))
    assert (got.payment_method, got.at_counter) == ("razorpay", False)


def test_concurrent_refund_and_shift_close_never_lose_a_refund(tenant):
    """A refund racing the close is either in the closed shift's totals or refused — never outside both."""
    schema = tenant[0]
    outcomes = set()
    for attempt in range(6):
        cashier = _user(tenant)
        shift = _open(tenant, cashier)
        invoice_id = _bill(tenant, 250)
        _pay(tenant, invoice_id, cashier, "cash")
        refund_first = attempt % 2 == 0

        async def go():
            engine = _engine(schema)
            maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

            async def refund():
                async with maker() as s:
                    if not refund_first:
                        await asyncio.sleep(0.05)
                    try:
                        sh = await cash_shifts.require_open_shift(s, cashier)
                        inv = await s.get(Invoice, invoice_id, with_for_update=True)
                        await asyncio.sleep(0.05)
                        await issue_credit_note(s, inv, cashier, reason="race", payment_method="cash", shift=sh)
                        await s.commit()
                        return "refunded"
                    except cash_shifts.ShiftError:
                        return "refused"

            async def close():
                async with maker() as s:
                    if refund_first:
                        await asyncio.sleep(0.02)
                    await cash_shifts.close_shift(s, shift["id"], cashier, counted={"cash": D("0")}, remarks="race")
                    await s.commit()
            try:
                outcome, _ = await asyncio.gather(refund(), close())
                return outcome
            finally:
                await engine.dispose()

        outcome = _run(go())
        outcomes.add(outcome)
        [row] = _run(_fetch(schema, "SELECT system_totals FROM cashier_shifts WHERE id = :i", i=shift["id"]))
        in_shift = _run(_fetch(schema, "SELECT count(*) AS n FROM refunds WHERE shift_id = :i", i=shift["id"]))[0]["n"]
        anywhere = _run(_fetch(schema, "SELECT count(*) AS n FROM refunds WHERE invoice_id = :i", i=invoice_id))[0]["n"]
        assert in_shift == anywhere
        if outcome == "refunded":
            assert in_shift == 1 and row["system_totals"]["cash"] == "0.00"   # 250 in, 250 back
        else:
            assert in_shift == 0 and row["system_totals"]["cash"] == "250.00"
    assert outcomes == {"refunded", "refused"}


# ── one invoice.paid per bill ─────────────────────────────────────────────────

def test_concurrent_payments_of_the_balance_record_one_payment_and_one_event(tenant):
    schema = tenant[0]
    cashier, other = _user(tenant), _user(tenant)
    _open(tenant, cashier)
    _open(tenant, other)
    invoice_id = _bill(tenant, 350)

    async def go():
        engine = _engine(schema)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def pay(user):
            async with maker() as s:
                try:
                    await pay_invoice(invoice_id, InvoicePayment(payment_method="cash"), session=s, current_user=user)
                    return "paid"
                except HTTPException as exc:
                    return exc.status_code
        try:
            return await asyncio.gather(pay(cashier), pay(other))
        finally:
            await engine.dispose()

    outcomes = _run(go())
    assert sorted(map(str, outcomes)) == ["400", "paid"]
    payments = _run(_fetch(schema, "SELECT count(*) AS n, sum(amount) AS s FROM payments WHERE invoice_id = :i",
                           i=invoice_id))[0]
    assert (payments["n"], payments["s"]) == (1, D("350.00"))
    events = _run(_fetch(schema, "SELECT count(*) AS n FROM outbox_events WHERE event_type = 'invoice.paid'"
                                 " AND aggregate_id = :i", i=invoice_id))[0]["n"]
    assert events == 1


# ── pharmacy ─────────────────────────────────────────────────────────────────

async def _pharmacy_bill(s, tenant, *, paid_by_shift=None, status="READY_FOR_BILLING", billing_status="AUTHORIZED"):
    """A pharmacy dispense with a paid (or unpaid) two-line bill. Returns (dispense, invoice, queue)."""
    schema, facility_id, tenant_id = tenant
    patient = Patient(uhid=f"PH-{uuid.uuid4().hex[:6]}", first_name="Test", last_name="Pharmacy", gender="other",
                      phone="9000000051")
    s.add(patient)
    await s.flush()
    visit = Visit(patient_id=patient.id, uhid=patient.uhid, status="CONSULTATION_COMPLETED", facility_id=facility_id)
    s.add(visit)
    await s.flush()
    rx = Prescription(visit_id=visit.id, uhid=patient.uhid, status="finalized", version=1)
    rx.items.append(PrescriptionItem(medicine="Test Medicine", quantity="2", final_quantity="2"))
    s.add(rx)
    location = PharmacyLocation(tenant_id=tenant_id, facility_id=facility_id, location_code=f"A50-{uuid.uuid4().hex[:12]}",
                                location_name="A50 Pharmacy", location_type="PHARMACY", active=True)
    s.add(location)
    await s.flush()
    queue = PharmacyQueue(prescription_id=rx.id, uhid=patient.uhid, status="dispensing")
    s.add(queue)
    await s.flush()
    dispense = PharmacyDispense(tenant_id=tenant_id, facility_id=facility_id, pharmacy_location_id=location.id,
                                prescription_id=rx.id, prescription_version=1, visit_id=visit.id,
                                patient_id=patient.id, pharmacy_queue_id=queue.id, status=status,
                                billing_status=billing_status)
    s.add(dispense)
    await s.flush()
    invoice = Invoice(visit_id=visit.id, uhid=patient.uhid, line_items=[], subtotal=D("106.00"), tax=D("6.00"),
                      total=D("118.00"), source="pharmacy_dispense", pharmacy_dispense_id=dispense.id,
                      pharmacy_queue_id=queue.id, status="pending", paid_amount=D("0"))
    s.add(invoice)
    await s.flush()
    s.add_all([
        InvoiceLine(invoice_id=invoice.id, line_no=1, source="pharmacy", description="Tab A", qty=D("1"),
                    rate=D("50"), taxable_value=D("50.00"), gst_rate=D("12"), cgst=D("3.00"), sgst=D("3.00"),
                    total=D("56.00")),
        InvoiceLine(invoice_id=invoice.id, line_no=2, source="pharmacy", description="Tab B", qty=D("1"),
                    rate=D("62"), taxable_value=D("62.00"), gst_rate=D("0"), total=D("62.00")),
    ])
    dispense.invoice_id = invoice.id
    await s.flush()
    if paid_by_shift is not None:
        await apply_payment(s, invoice, amount=invoice.balance, payment_method="cash", shift=paid_by_shift)
    await s.commit()
    return dispense, invoice, queue


def test_pharmacy_cancel_refunds_through_a_credit_note_in_the_cashiers_shift(tenant):
    schema, facility_id, _ = tenant
    pharmacist = _user(tenant, "pharmacist")
    shift = _open(tenant, pharmacist)

    async def setup(s):
        sh = await cash_shifts.require_open_shift(s, pharmacist)
        return await _pharmacy_bill(s, tenant, paid_by_shift=sh)
    dispense, invoice, _ = _call(tenant, setup)

    result = _call(tenant, lambda s: cancel_pharmacy_dispense(
        dispense.id, PharmacyReservationRelease(reason="Patient cancelled before dispense"), facility_id=facility_id,
        session=s, current_user=pharmacist))
    assert result.status == "CANCELLED"

    [inv] = _run(_fetch(schema, "SELECT status, paid_amount, refunded_amount FROM invoices WHERE id = :i", i=invoice.id))
    assert inv == {"status": "refunded", "paid_amount": D("118.00"), "refunded_amount": D("118.00")}
    [note] = _run(_fetch(schema, "SELECT id, total, taxable_value, cgst, sgst, igst FROM credit_notes"
                                 " WHERE invoice_id = :i", i=invoice.id))
    assert note["total"] == D("118.00") == note["taxable_value"] + note["cgst"] + note["sgst"] + note["igst"]
    assert (note["cgst"], note["sgst"]) == (D("3.00"), D("3.00"))
    per_line = _run(_fetch(schema, "SELECT l.total, c.total AS credited FROM invoice_lines l JOIN credit_note_lines c"
                                   " ON c.invoice_line_id = l.id WHERE l.invoice_id = :i", i=invoice.id))
    assert len(per_line) == 2 and all(r["total"] == r["credited"] for r in per_line)
    [refund] = _run(_fetch(schema, "SELECT amount, payment_method, shift_id, credit_note_id FROM refunds"
                                   " WHERE invoice_id = :i", i=invoice.id))
    assert refund == {"amount": D("118.00"), "payment_method": "cash", "shift_id": shift["id"],
                      "credit_note_id": note["id"]}

    closed = _call(tenant, lambda s: close_shift(shift["id"], ShiftClose(counted={"cash": D("0")}), session=s,
                                                 current_user=pharmacist))
    assert closed["system_totals"] == {"cash": "0.00"} and closed["total_variance"] == D("0.00")


def test_pharmacy_cancel_of_a_counter_paid_bill_needs_an_open_shift(tenant):
    schema, facility_id, _ = tenant
    cashier, pharmacist = _user(tenant, "pharmacist"), _user(tenant, "pharmacist")
    _open(tenant, cashier)

    async def setup(s):
        sh = await cash_shifts.require_open_shift(s, cashier)
        return await _pharmacy_bill(s, tenant, paid_by_shift=sh)
    dispense, invoice, _ = _call(tenant, setup)
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: cancel_pharmacy_dispense(
            dispense.id, PharmacyReservationRelease(reason="no shift open"), facility_id=facility_id, session=s,
            current_user=pharmacist))
    assert exc.value.status_code == 409
    [inv] = _run(_fetch(schema, "SELECT status FROM invoices WHERE id = :i", i=invoice.id))
    assert inv["status"] == "paid"
    assert _run(_fetch(schema, "SELECT count(*) AS n FROM credit_notes WHERE invoice_id = :i", i=invoice.id))[0]["n"] == 0


def test_online_pharmacy_bill_without_razorpay_is_refused_before_any_invoice(tenant):
    schema = tenant[0]
    pharmacist = _user(tenant, "pharmacist")

    async def setup(s):
        dispense, invoice, queue = await _pharmacy_bill(s, tenant, billing_status="PENDING")
        await s.delete(await s.get(Invoice, invoice.id))  # not billed yet
        dispense.invoice_id = None
        await s.commit()
        return dispense, queue
    dispense, queue = _call(tenant, setup)
    before = _run(_fetch(schema, "SELECT count(*) AS n FROM invoices"))[0]["n"]
    payload = PharmacyBillCreate(payment_method="online", line_items=[PharmacyLineItem(name="Tab A", qty=1, mrp=56)])
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: bill_pharmacy_dispense(queue.id, payload, session=s, current_user=pharmacist))
    assert exc.value.status_code == 409
    assert "Razorpay" in exc.value.detail
    assert _run(_fetch(schema, "SELECT count(*) AS n FROM invoices"))[0]["n"] == before
    [row] = _run(_fetch(schema, "SELECT invoice_id FROM pharmacy_dispenses WHERE id = :i", i=dispense.id))
    assert row["invoice_id"] is None


def test_migration_is_reversible():
    schema = f"a50m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0120")
        cols = {r["column_name"] for r in _run(_fetch(schema, "SELECT column_name FROM information_schema.columns"
                                                              " WHERE table_schema = :s AND table_name = 'refunds'",
                                                      s=schema))}
        assert not cols & {"payment_method", "shift_id", "refunded_by"}
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
