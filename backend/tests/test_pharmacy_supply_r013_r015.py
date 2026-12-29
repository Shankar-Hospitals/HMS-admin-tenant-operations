"""HMS-R013 (give what is in stock), R014 (batch, expiry and maker on the bill) and R015 (release of held stock)."""
import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import billing as billing_api
from app.api.v1.pharmacy import (
    approve_substitution, bill_pharmacy_dispense, cancel_pharmacy_dispense, current_pharmacy_dispense,
    list_pharmacy_dispense_items, list_pharmacy_queue, prepare_dispense_supply, start_pharmacy_queue_item,
    update_pharmacy_status, validate_pharmacy_dispense_route,
)
from app.core.invoice_pdf_service import _description, build_invoice_pdf, canonical_invoice_snapshot
from app.models.tenant.department import Department
from app.models.tenant.dosage_form import DosageForm
from app.models.tenant.generic_medicine import GenericMedicine
from app.models.tenant.hospital_formulary import HospitalFormulary
from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.invoice import Invoice
from app.models.tenant.manufacturer import Manufacturer
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.patient import Patient
from app.models.tenant.pharmacy_location import PharmacyLocation
from app.models.tenant.pharmacy_queue import PharmacyQueue
from app.models.tenant.prescription import Prescription, PrescriptionItem
from app.models.tenant.visit import Visit
from app.schemas.invoice import InvoicePayment, PharmacyBillCreate, PharmacyLineItem
from app.schemas.pharmacy import (
    PharmacyDispenseStart, PharmacyLinePlan, PharmacyReservationRelease, PharmacyStatusUpdate, PharmacySubstitutionCreate,
    PharmacySupplyPlan,
)
from app.services import pharmacy_dispensing
from app.services.invoice_lines import invoice_lines
from app.services.stock_hold_expiry import StockHoldExpiryJob
from app.worker.jobs import default_jobs
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _engine, _exec, _fetch, _run

D = Decimal


def _med(name, prescribed="10", batches=(("B1", "20", 200, "10"),), *, controlled=False, free_text=False, substitute=None):
    """A prescribed medicine; ``batches`` are (number, stock, days to expiry, MRP). ``substitute`` is an equal product."""
    return SimpleNamespace(name=name, prescribed=prescribed, batches=batches, controlled=controlled, free_text=free_text,
                           substitute=substitute)


class Order:
    """A finalised prescription in the pharmacy queue, driven through the API functions the screen calls."""

    def __init__(self, tenant, *meds):  # noqa: F811
        self.tenant, self.meds = tenant, meds
        self.user = _user(tenant, "pharmacist")
        self.queue_id, self.location_id, self.visit_id, self.products = _call(tenant, self._create)

    async def _create(self, s):
        _, facility_id, tenant_id = self.tenant
        tag = uuid.uuid4().hex[:8]
        patient = Patient(uhid=f"R13-{tag}", first_name="Test", last_name="Supply", gender="other", phone="9000000013")
        maker = Manufacturer(code=f"M-{tag}", name="Acme & Sons")
        form = DosageForm(code=f"F-{tag}", name="Tablet", calculation_type="UNIT")
        department = Department(name=f"Dept {tag}")
        location = PharmacyLocation(tenant_id=tenant_id, facility_id=facility_id, location_code=f"R13-{tag}",
                                    location_name="R13 Pharmacy", location_type="PHARMACY", active=True)
        s.add_all([patient, maker, form, department, location])
        await s.flush()
        visit = Visit(patient_id=patient.id, uhid=patient.uhid, status="CONSULTATION_COMPLETED", facility_id=facility_id)
        s.add(visit)
        await s.flush()
        rx = Prescription(visit_id=visit.id, uhid=patient.uhid, status="finalized", version=1)
        products = {}
        for n, med in enumerate(self.meds):
            generic = GenericMedicine(code=f"G-{tag}-{n}", name=med.name)
            s.add(generic)
            await s.flush()
            for product in filter(None, (med, med.substitute)):
                if product.free_text:
                    continue
                row = MedicineProduct(code=f"P-{tag}-{n}-{product.name}", generic_medicine_id=generic.id, brand_name=product.name,
                                      strength="500 mg", dosage_form_id=form.id, manufacturer_id=maker.id, hsn_code="3004",
                                      gst_rate=D("12"), is_controlled_drug=product.controlled)
                s.add(row)
                await s.flush()
                products[product.name] = row.id
                s.add(HospitalFormulary(medicine_product_id=row.id, department_id=department.id, is_approved=True))
                for number, stock, days, mrp in product.batches:
                    s.add(InventoryBatch(
                        tenant_id=tenant_id, facility_id=facility_id, pharmacy_location_id=location.id, medicine_id=row.id,
                        batch_number=number, expiry_date=datetime.now(timezone.utc).date() + timedelta(days=days),
                        purchase_rate=D("5"), mrp=D(mrp), received_quantity=D(stock), available_quantity=D(stock)))
            rx.items.append(PrescriptionItem(medicine=med.name, medicine_product_id=products.get(med.name),
                                             quantity=med.prescribed, final_quantity=med.prescribed))
        s.add(rx)
        await s.flush()
        queue = PharmacyQueue(prescription_id=rx.id, uhid=patient.uhid, status="pending")
        s.add(queue)
        await s.commit()
        return queue.id, location.id, visit.id, products

    def api(self, fn, *args, **kwargs):
        return _call(self.tenant, lambda s: fn(*args, session=s, current_user=self.user, **kwargs))

    def start(self):
        facility = self.tenant[1]
        self.dispense_id = self.api(start_pharmacy_queue_item, self.queue_id, PharmacyDispenseStart(
            facility_id=facility, pharmacy_location_id=self.location_id)).dispense_id
        self.api(validate_pharmacy_dispense_route, self.dispense_id, facility)
        return self

    def lines(self):
        rows = _call(self.tenant, lambda s: list_pharmacy_dispense_items(self.dispense_id, self.tenant[1], session=s, _=self.user))
        return {row["prescribed_name_snapshot"]: SimpleNamespace(**row) for row in rows}

    def prepare(self, **plan):
        """``name=(give, outside)``; a name is written with _ for spaces."""
        lines = self.lines()
        return self.api(prepare_dispense_supply, self.dispense_id, PharmacySupplyPlan(lines=[
            PharmacyLinePlan(dispense_item_id=lines[name].id, give=D(give), outside=D(outside))
            for name, (give, outside) in plan.items()]), self.tenant[1])

    def bill(self, **kwargs):
        return self.api(bill_pharmacy_dispense, self.queue_id, PharmacyBillCreate(payment_method="cash", **kwargs))

    def status(self):
        return self.one("SELECT status FROM pharmacy_queue WHERE id = :i", i=self.queue_id)["status"]

    def dispense(self):
        return self.one("SELECT status, billing_status, fulfillment_mode FROM pharmacy_dispenses WHERE id = :i", i=self.dispense_id)

    def stock(self, name, batch="B1"):
        row = self.one("SELECT available_quantity AS a, reserved_quantity AS r FROM inventory_batches"
                       " WHERE medicine_id = :m AND batch_number = :b", m=self.products[name], b=batch)
        return row["a"], row["r"]

    def one(self, sql, **params):
        [row] = _run(_fetch(self.tenant[0], sql, **params))
        return row

    def age_hold(self):
        _run(_exec(self.tenant[0], "UPDATE pharmacy_stock_reservations SET expires_at = now() - interval '1 minute'"
                                   " WHERE dispense_id = :i AND status = 'ACTIVE'", i=self.dispense_id))

    def invoice_lines(self, invoice_id):
        return _call(self.tenant, lambda s: invoice_lines(s, invoice_id))


@pytest.fixture
def order(tenant):  # noqa: F811
    def make(*meds):
        made = Order(tenant, *meds)
        _open(tenant, made.user)
        return made
    return make


# ── R013: give what is in stock ──────────────────────────────────────────────

def test_one_medicine_out_of_stock_does_not_hold_back_the_other(order):
    o = order(_med("Alpha"), _med("Beta", batches=())).start()
    lines = o.lines()
    assert (lines["Alpha"].in_stock, lines["Beta"].in_stock, lines["Beta"].batches) == (D("20"), 0, [])
    assert lines["Alpha"].manufacturer == "Acme & Sons" and lines["Alpha"].batches[0]["mrp"] == D("10")

    assert o.prepare(Alpha=("10", "0"), Beta=("0", "0")).status == "PARTIALLY_FULFILLED"
    invoice = o.bill()

    assert (invoice.status, invoice.total) == ("paid", D("100.00"))
    assert [line.description for line in o.invoice_lines(invoice.id)] == ["Alpha"]
    assert o.status() == "partially_dispensed" and o.dispense()["status"] == "CONFIRMED"
    assert o.stock("Alpha") == (D("10"), D("0"))
    # still on the pharmacist's list, and nothing in progress: the rest can be started
    assert o.api(current_pharmacy_dispense, o.queue_id).dispense is None


def test_short_stock_is_given_and_the_rest_later_without_billing_twice(order):
    o = order(_med("Alpha", batches=(("B1", "4", 200, "10"),)), _med("Beta")).start()
    o.prepare(Alpha=("4", "0"), Beta=("10", "0"))
    assert o.bill().total == D("140.00")
    _run(_exec(o.tenant[0], "UPDATE inventory_batches SET available_quantity = 30 WHERE medicine_id = :m", m=o.products["Alpha"]))

    first = o.dispense_id
    o.start()
    assert o.dispense_id != first and o.status() == "dispensing"
    lines = o.lines()
    assert set(lines) == {"Alpha"} and lines["Alpha"].prescribed_quantity == D("6")   # only what is owed
    assert o.prepare(Alpha=("6", "0")).status == "READY_FOR_BILLING"
    assert o.bill().total == D("60.00")
    assert o.status() == "dispensed" and o.stock("Alpha") == (D("24"), D("0"))
    sent = o.one("SELECT count(*) AS n FROM notifications WHERE template_key = 'prescription_ready' AND patient_id ="
                 " (SELECT patient_id FROM visits WHERE id = :v)", v=o.visit_id)["n"]
    assert sent == 1                                    # the prescription is sent once, with the first part


def test_a_medicine_bought_outside_finishes_the_order(order):
    o = order(_med("Alpha"), _med("Beta", batches=())).start()
    assert o.prepare(Alpha=("10", "0"), Beta=("0", "10")).status == "READY_FOR_BILLING"
    assert o.dispense()["fulfillment_mode"] == "PARTIAL_MIXED"
    assert o.bill().total == D("100.00")
    assert o.status() == "dispensed"


@pytest.mark.parametrize(("outside", "status"), [("10", "dispensed"), ("4", "partially_dispensed")])
def test_an_order_bought_outside_ends_without_a_bill(order, outside, status):
    o = order(_med("Beta", batches=())).start()
    assert o.prepare(Beta=("0", outside)).status == "OUTSIDE_FULFILLED"
    assert o.status() == status and o.dispense()["billing_status"] == "NOT_REQUIRED"
    assert o.one("SELECT count(*) AS n FROM invoices WHERE pharmacy_queue_id = :i", i=o.queue_id)["n"] == 0


def test_a_medicine_typed_as_free_text_can_only_be_bought_outside(order):
    o = order(_med("Alpha"), _med("Typed", free_text=True)).start()
    with pytest.raises(HTTPException) as exc:
        o.prepare(Alpha=("10", "0"), Typed=("1", "0"))
    assert exc.value.status_code == 409
    assert o.prepare(Alpha=("10", "0"), Typed=("0", "10")).status == "READY_FOR_BILLING"


def test_a_controlled_medicine_is_never_part_filled(order):
    o = order(_med("Ctrl", controlled=True), _med("Alpha")).start()
    assert o.lines()["Ctrl"].is_controlled_drug
    with pytest.raises(HTTPException) as exc:
        o.prepare(Ctrl=("4", "0"), Alpha=("10", "0"))
    assert exc.value.status_code == 409 and "controlled" in exc.value.detail
    assert o.dispense()["status"] == "VALIDATED" and o.stock("Alpha") == (D("20"), D("0"))
    assert o.prepare(Ctrl=("0", "0"), Alpha=("10", "0")).status == "PARTIALLY_FULFILLED"


@pytest.mark.parametrize(("plan", "message"), [
    (("11", "0"), "more than the prescribed"), (("6", "5"), "more than the prescribed"), (("0", "0"), "Enter what to give"),
    (("5", "0"), "only 3 in stock"),
])
def test_a_plan_that_does_not_fit_changes_nothing(order, plan, message):
    o = order(_med("Alpha", batches=(("B1", "3", 200, "10"),))).start()
    with pytest.raises(HTTPException) as exc:
        o.prepare(Alpha=plan)
    assert exc.value.status_code == 409 and message in exc.value.detail
    assert o.dispense()["status"] == "VALIDATED" and o.stock("Alpha") == (D("3"), D("0"))
    assert o.lines()["Alpha"].outside_purchase_quantity == 0


def test_an_equal_product_can_be_given_instead_and_is_what_the_bill_shows(order):
    o = order(_med("Alpha", batches=(), substitute=_med("Alfa", batches=(("S1", "50", 90, "7"),)))).start()
    line = o.lines()["Alpha"]
    [option] = line.substitutes
    assert (option["name"], option["in_stock"]) == ("Alfa 500 mg", D("50"))

    def substitute(product, reason="Out of stock"):
        o.api(approve_substitution, o.dispense_id, PharmacySubstitutionCreate(
            dispense_item_id=line.id, dispensed_medicine_product_id=o.products[product], substitution_reason=reason), o.tenant[1])
    substitute("Alfa")
    substitute("Alpha", "Back to the prescribed one")
    assert o.lines()["Alpha"].substitute_name is None
    substitute("Alfa")
    assert o.lines()["Alpha"].substitute_name == "Alfa 500 mg"

    o.prepare(Alpha=("10", "0"))
    [billed] = o.invoice_lines(o.bill().id)
    assert (billed.description, billed.details["batch"], billed.rate) == ("Alfa 500 mg", "S1", D("7.00"))
    assert o.stock("Alfa", "S1") == (D("40"), D("0"))


def test_the_same_medicine_on_two_lines_is_taken_from_one_batch(order):
    o = order(_med("Alpha", "3"))
    async def second(s):
        rx = (await s.get(PharmacyQueue, o.queue_id)).prescription_id
        s.add(PrescriptionItem(prescription_id=rx, medicine="Alpha night", medicine_product_id=o.products["Alpha"],
                               quantity="2", final_quantity="2"))
        await s.commit()
    _call(o.tenant, second)
    o.start().prepare(**{"Alpha": ("3", "0"), "Alpha night": ("2", "0")})
    assert o.bill().total == D("50.00")
    assert o.stock("Alpha") == (D("15"), D("0"))


def test_cancelling_the_rest_keeps_what_was_given(order):
    o = order(_med("Alpha"), _med("Beta")).start()
    o.prepare(Alpha=("10", "0"), Beta=("0", "0"))
    o.bill()
    with pytest.raises(HTTPException) as exc:       # nothing in progress: a part-given order is not cancelled
        o.api(update_pharmacy_status, o.queue_id, PharmacyStatusUpdate(status="cancelled", notes="x"))
    assert exc.value.status_code == 409

    for cancel in ("window", "list"):
        o.start().prepare(Beta=("10", "0"))
        assert o.stock("Beta") == (D("20"), D("10"))
        if cancel == "window":
            o.api(cancel_pharmacy_dispense, o.dispense_id, PharmacyReservationRelease(reason="Later"), o.tenant[1])
        else:
            o.api(update_pharmacy_status, o.queue_id, PharmacyStatusUpdate(status="cancelled", notes="Later"))
        assert o.status() == "partially_dispensed" and o.stock("Beta") == (D("20"), D("0"))


def test_two_pharmacists_preparing_the_same_order_hold_the_stock_once(order):
    o = order(_med("Alpha")).start()
    plan = PharmacySupplyPlan(lines=[PharmacyLinePlan(dispense_item_id=o.lines()["Alpha"].id, give=D("10"))])

    async def go():
        engine = _engine(o.tenant[0])
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def attempt():
            async with maker() as s:
                try:
                    return (await prepare_dispense_supply(o.dispense_id, plan, o.tenant[1], session=s, current_user=o.user)).status
                except HTTPException as exc:
                    return exc.status_code
        try:
            return await asyncio.gather(*(attempt() for _ in range(4)))
        finally:
            await engine.dispose()
    results = _run(go())
    assert sorted(map(str, results)) == ["409", "409", "409", "READY_FOR_BILLING"]
    assert o.stock("Alpha") == (D("20"), D("10"))


# ── R014: batch, expiry and maker on the bill ────────────────────────────────

def test_the_bill_has_one_line_per_batch_and_ignores_what_the_client_sends(order):
    o = order(_med("Alpha", batches=(("LATE", "20", 400, "12"), ("EARLY", "6", 100, "10")))).start()
    o.prepare(Alpha=("10", "0"))
    invoice = o.bill(line_items=[PharmacyLineItem(name="Alpha", qty=1, mrp=1, batch="FAKE", expiry="01/2020", mfr="Nobody")])

    lines = o.invoice_lines(invoice.id)
    expiry = lambda days: (datetime.now(timezone.utc).date() + timedelta(days=days)).strftime("%m/%Y")  # noqa: E731
    assert [(li.qty, li.rate, li.details["batch"], li.details["expiry"], li.details["mfr"], li.hsn_sac) for li in lines] == [
        (D("6"), D("10"), "EARLY", expiry(100), "Acme & Sons", "3004"),
        (D("4"), D("12"), "LATE", expiry(400), "Acme & Sons", "3004")]
    assert invoice.total == D("108.00")

    ledger = _run(_fetch(o.tenant[0], "SELECT b.batch_number AS batch, -t.quantity AS qty, t.reference_id::text AS ref"
                                      " FROM stock_transactions t JOIN inventory_batches b ON b.id = t.inventory_batch_id"
                                      " WHERE b.medicine_id = :m", m=o.products["Alpha"]))
    assert {(li.details["batch"], li.qty, li.source_ref) for li in lines} == {(r["batch"], r["qty"], r["ref"]) for r in ledger}


def test_the_printed_bill_shows_the_batch_and_older_bills_stay_as_they_were(order):
    o = order(_med("Alpha")).start()
    o.prepare(Alpha=("10", "0"))
    invoice_id = o.bill().id

    def snapshot():
        async def read(s):
            invoice = await s.get(Invoice, invoice_id)
            return canonical_invoice_snapshot({"id": invoice.id, "visit_id": invoice.visit_id, "lines": await invoice_lines(s, invoice.id)})
        return _call(o.tenant, read)
    first = snapshot()
    assert json.dumps(first) == json.dumps(snapshot())       # a reprint is the same document
    [line] = first["lines"]
    assert line["batch"]["batch"] == "B1" and "Batch B1, Exp " in _description(line) and "Acme &amp; Sons" in _description(line)
    assert build_invoice_pdf({**first, "invoice": {**first["invoice"]}})[:4] == b"%PDF"

    _run(_exec(o.tenant[0], "UPDATE invoice_lines SET details = details || '{\"batch\": \"\", \"expiry\": \"\", \"mfr\": \"\"}'"
                            " WHERE invoice_id = :i", i=invoice_id))
    assert "batch" not in snapshot()["lines"][0]


# ── R015: stock held too long goes back ──────────────────────────────────────

def _run_job(tenant):  # noqa: F811
    async def go():
        engine = _engine(tenant[0])
        try:
            return await StockHoldExpiryJob(async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)).run(tenant[0])
        finally:
            await engine.dispose()
    return _run(go())


def test_an_old_hold_is_released_and_the_order_can_be_started_again(order):
    o = order(_med("Alpha")).start()
    o.prepare(Alpha=("10", "0"))
    hold = o.api(current_pharmacy_dispense, o.queue_id).hold_expires_at
    assert timedelta(minutes=28) < hold - datetime.now(timezone.utc) <= timedelta(minutes=30)
    row = next(r for r in _call(o.tenant, lambda s: list_pharmacy_queue(status_filter="dispensing", page=1, page_size=100, session=s, _=o.user))
               if r.id == o.queue_id)
    assert row.hold_expires_at == hold

    _run_job(o.tenant)
    assert o.stock("Alpha") == (D("20"), D("10"))            # not yet
    o.age_hold()
    assert _run_job(o.tenant) == 1
    assert o.stock("Alpha") == (D("20"), D("0")) and o.status() == "pending" and o.dispense()["status"] == "EXPIRED"
    assert o.one("SELECT count(*) AS n FROM audit_logs WHERE action = 'STOCK_HOLD_EXPIRED' AND resource_id = :i",
                 i=str(o.dispense_id))["n"] == 1
    assert _run_job(o.tenant) == 0

    o.start().prepare(Alpha=("10", "0"))
    assert o.bill().total == D("100.00") and o.status() == "dispensed"


def test_an_old_hold_on_the_rest_of_an_order_keeps_what_was_given(order):
    o = order(_med("Alpha"), _med("Beta")).start()
    o.prepare(Alpha=("10", "0"), Beta=("0", "0"))
    o.bill()
    o.start().prepare(Beta=("10", "0"))
    o.age_hold()
    assert _run_job(o.tenant) == 1
    assert o.status() == "partially_dispensed" and o.stock("Beta") == (D("20"), D("0"))


def _unpaid_bill(o, **values):
    """The bill of an order whose payment has not been taken."""
    invoice_id = uuid.uuid4()

    async def go(s):
        s.add(Invoice(id=invoice_id, visit_id=o.visit_id, uhid="R13", line_items=[], subtotal=D("100"), total=D("100"), paid_amount=D("0"),
                      source="pharmacy_dispense", pharmacy_dispense_id=o.dispense_id, pharmacy_queue_id=o.queue_id,
                      status="pending", **values))
        await s.commit()
    _call(o.tenant, go)
    _run(_exec(o.tenant[0], "UPDATE pharmacy_dispenses SET invoice_id = :v WHERE id = :i", v=invoice_id, i=o.dispense_id))
    return invoice_id


def test_the_unpaid_bill_is_cancelled_with_the_hold(order):
    o = order(_med("Alpha")).start()
    o.prepare(Alpha=("10", "0"))
    invoice_id = _unpaid_bill(o)
    o.age_hold()
    assert _run_job(o.tenant) == 1
    assert o.one("SELECT status, cancel_reason FROM invoices WHERE id = :i", i=invoice_id) == {
        "status": "cancelled", "cancel_reason": "Stock hold time passed"}


def test_stock_stays_held_while_an_online_payment_can_still_arrive(order):
    o = order(_med("Alpha")).start()
    o.prepare(Alpha=("10", "0"))
    _unpaid_bill(o, razorpay_order_id=f"order_{uuid.uuid4().hex[:10]}")
    o.age_hold()
    assert _run_job(o.tenant) == 0
    assert o.stock("Alpha") == (D("20"), D("10")) and o.status() == "dispensing"


def test_a_batch_being_counted_does_not_stop_the_other_orders(order):
    counted, normal = (order(_med("Alpha")).start() for _ in range(2))
    for o in (counted, normal):
        o.prepare(Alpha=("10", "0"))
        o.age_hold()
    original = pharmacy_dispensing.assert_inventory_batch_not_frozen

    def frozen(batch, **kwargs):
        if batch.medicine_id == counted.products["Alpha"]:
            raise ValueError("Inventory batch is frozen by an active stock count")
        return original(batch, **kwargs)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pharmacy_dispensing, "assert_inventory_batch_not_frozen", frozen)
        assert _run_job(counted.tenant) == 1
    assert (normal.status(), counted.status()) == ("pending", "dispensing")
    assert _run_job(counted.tenant) == 1


def test_paying_while_the_hold_runs_out_never_takes_money_for_released_stock(order):
    cashier = None
    seen = set()
    for attempt_no in range(8):
        o = order(_med("Alpha")).start()
        o.prepare(Alpha=("10", "0"))
        invoice_id = _unpaid_bill(o)
        o.age_hold()
        if cashier is None:
            cashier = _user(o.tenant, "billing_officer")
            _open(o.tenant, cashier)

        async def go(first=attempt_no % 2):
            engine = _engine(o.tenant[0])
            maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

            async def pay():
                await asyncio.sleep(0.01 * first)
                async with maker() as s:
                    try:
                        await billing_api.pay_invoice(invoice_id, InvoicePayment(payment_method="cash"), session=s,
                                                      current_user=cashier)
                    except HTTPException as exc:
                        assert exc.status_code in (400, 409), exc.detail
            try:
                await asyncio.gather(pay(), StockHoldExpiryJob(maker).run(o.tenant[0]))
            finally:
                await engine.dispose()
        _run(go())
        bill = o.one("SELECT status, paid_amount FROM invoices WHERE id = :i", i=invoice_id)
        state = (bill["status"], o.dispense()["status"], o.status(), *o.stock("Alpha"))
        assert state in {("paid", "CONFIRMED", "dispensed", D("10"), D("0")), ("cancelled", "EXPIRED", "pending", D("20"), D("0"))}
        seen.add(state[0])
    assert seen


def test_the_worker_runs_the_release_for_every_hospital():
    [job] = [job for job in default_jobs() if job.name == "pharmacy_stock_hold_expiry"]
    assert job.per_tenant and job.interval_seconds <= 300
