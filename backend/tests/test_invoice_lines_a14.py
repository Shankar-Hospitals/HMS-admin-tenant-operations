"""A-14: invoice lines with GST breakup and the visit's consolidated bill."""
import random
import re
import uuid
import zlib
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.api.v1 import billing as billing_api
from app.api.v1 import queue as queue_api
from app.api.v1.billing import create_invoice, get_invoice_by_visit, get_visit_statement, pay_invoice
from app.api.v1.queue import issue_token
from app.core.invoice_pdf_service import build_invoice_pdf, canonical_invoice_snapshot
from app.models.tenant.invoice import Invoice, InvoiceLine
from app.models.tenant.visit import Visit
from app.schemas.invoice import InvoiceCreate, InvoicePayment, LineItem
from app.schemas.queue import QueueTokenCreate
from app.services.invoice_lines import LineInput, add_lines, allocate_discount, compute_line
from app.services.lab_billing_service import create_lab_invoice_if_needed
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

D = Decimal


# ── line arithmetic ───────────────────────────────────────────────────────────

def test_exclusive_line_splits_gst_into_equal_cgst_and_sgst():
    a = compute_line(LineInput(description="Procedure", qty=D("3"), rate=D("999.99"), discount=D("10"),
                               gst_rate=D("18")))
    assert a.taxable_value == D("2989.97")           # 2999.97 − 10
    assert a.cgst == a.sgst == D("269.10")           # 2989.97 × 9 % = 269.0973
    assert a.igst == D("0")
    assert a.total == D("3528.17")


def test_interstate_line_charges_igst():
    a = compute_line(LineInput(description="Procedure", rate=D("1000"), gst_rate=D("18"), interstate=True))
    assert (a.cgst, a.sgst, a.igst, a.total) == (D("0"), D("0"), D("180.00"), D("1180.00"))


def test_inclusive_line_carves_tax_out_of_mrp_without_changing_what_the_patient_pays():
    a = compute_line(LineInput(description="Tab", qty=D("2"), rate=D("105.00"), gst_rate=D("5"), tax_inclusive=True))
    assert (a.taxable_value, a.cgst, a.sgst, a.total) == (D("200.00"), D("5.00"), D("5.00"), D("210.00"))
    # rounding paisa stays in the taxable value
    b = compute_line(LineInput(description="Syrup", rate=D("99.99"), gst_rate=D("12"), tax_inclusive=True))
    assert (b.cgst, b.sgst) == (D("5.36"), D("5.36"))
    assert b.taxable_value == D("89.27")
    assert b.total == D("99.99")


def test_line_validation():
    with pytest.raises(ValueError):
        compute_line(LineInput(description="x", rate=D("10"), discount=D("11")))
    with pytest.raises(ValueError):
        compute_line(LineInput(description="x", rate=D("10"), qty=D("0")))
    with pytest.raises(ValueError):
        compute_line(LineInput(description="x", rate=D("10"), gst_rate=D("101")))


def test_bill_discount_is_spread_to_the_paisa():
    lines = [LineInput(description=str(i), rate=r) for i, r in enumerate((D("100"), D("200"), D("33.33")))]
    allocate_discount(lines, D("50.00"))
    assert sum(li.discount for li in lines) == D("50.00")
    assert lines[1].discount > lines[0].discount > lines[2].discount
    with pytest.raises(ValueError):
        allocate_discount([LineInput(description="x", rate=D("10"))], D("10.01"))


class _FakeSession:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    async def execute(self, *_a, **_k):  # no existing lines
        class _R:
            def scalars(self):
                return self

            def all(self):
                return []
        return _R()

    async def scalar(self, *_a, **_k):  # no billing step to follow (HMS-R007)
        return None

    async def flush(self):
        return None


@pytest.mark.asyncio
async def test_invoice_totals_reconcile_with_lines_for_random_bills():
    rnd = random.Random(14)
    for _ in range(200):
        inputs = []
        for n in range(rnd.randint(1, 8)):
            rate = D(rnd.randint(0, 500000)) / 100
            qty = D(rnd.randint(1, 5))
            inputs.append(LineInput(description=f"L{n}", qty=qty, rate=rate,
                                    discount=(rate * qty * D(rnd.randint(0, 30)) / 100).quantize(D("0.01")),
                                    gst_rate=D(rnd.choice([0, 5, 12, 18, 28])),
                                    tax_inclusive=rnd.random() < 0.4, interstate=rnd.random() < 0.1))
        invoice = Invoice(id=uuid.uuid4(), visit_id=uuid.uuid4(), uhid="X", status="draft", paid_amount=D("0"))
        await add_lines(_FakeSession(), invoice, inputs)
        assert invoice.total == invoice.subtotal - invoice.discount + invoice.tax
        assert invoice.total == sum(D(str(li["total"])) for li in invoice.line_items).quantize(D("0.01"))
        for li in invoice.line_items:
            assert D(str(li["taxable_value"])) + D(str(li["cgst"])) + D(str(li["sgst"])) + D(str(li["igst"])) \
                == D(str(li["total"]))


# ── PDF ───────────────────────────────────────────────────────────────────────

def _pdf_text(pdf: bytes) -> str:
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\n?endstream", pdf, re.S):
        data = m.group(1).strip()
        if data.endswith(b"~>"):
            import base64
            data = base64.a85decode(data[:-2])
        try:
            data = zlib.decompress(data)
        except zlib.error:
            pass
        out.append(data.decode("latin-1"))
    return "".join(out)


def _snapshot():
    inv_id, visit_id = uuid.UUID(int=1), uuid.UUID(int=2)
    lines = [
        InvoiceLine(line_no=1, description="Consultation Fee — Dr. A", hsn_sac="9993", qty=D("1.000"),
                    rate=D("500.00"), discount=D("0.00"), taxable_value=D("500.00"), gst_rate=D("0.00"),
                    cgst=D("0"), sgst=D("0"), igst=D("0"), total=D("500.00")),
        InvoiceLine(line_no=2, description="Dressing", hsn_sac="9993", qty=D("2.000"), rate=D("150.00"),
                    discount=D("10.00"), taxable_value=D("290.00"), gst_rate=D("18.00"), cgst=D("26.10"),
                    sgst=D("26.10"), igst=D("0"), total=D("342.20")),
    ]
    return canonical_invoice_snapshot({
        "id": inv_id, "visit_id": visit_id, "uhid": "UH1", "lines": lines, "line_items": [],
        "subtotal": D("800.00"), "discount": D("10.00"), "tax": D("52.20"), "total": D("842.20"),
        "paid_amount": D("0"), "status": "pending", "payment_method": None, "receipt_number": None,
        "source": "visit", "created_at": datetime(2026, 12, 11, 5, 0, tzinfo=timezone.utc), "paid_at": None,
        "patient_id": None, "patient_name": "Test Patient", "patient_phone": None,
    })


def test_invoice_snapshot_carries_gst_lines_and_summary():
    snap = _snapshot()
    assert snap["lines"][1] == {
        "line_no": 2, "description": "Dressing", "hsn_sac": "9993", "qty": "2", "rate": "150.00",
        "discount": "10.00", "taxable_value": "290.00", "gst_rate": "18.00", "cgst": "26.10", "sgst": "26.10",
        "igst": "0.00", "total": "342.20",
    }
    assert snap["gst_summary"] == [
        {"gst_rate": "0.00", "taxable_value": "500.00", "cgst": "0.00", "sgst": "0.00", "igst": "0.00"},
        {"gst_rate": "18.00", "taxable_value": "290.00", "cgst": "26.10", "sgst": "26.10", "igst": "0.00"},
    ]


def test_invoice_pdf_shows_gst_breakup():
    pdf = build_invoice_pdf(_snapshot())
    assert pdf.startswith(b"%PDF")
    text = _pdf_text(pdf)
    for needle in ("HSN/SAC", "Taxable", "CGST", "SGST", "IGST", "GST summary", "342.20", "26.10", "842.20"):
        assert needle in text, needle


# ── PostgreSQL: consolidated visit bill ───────────────────────────────────────

@pytest.fixture(scope="module")
def tenant():
    schema = f"a14_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _no_gateway(monkeypatch):
    async def _no_keys(session, tenant_schema):
        return None

    async def _broadcast(*_a, **_k):
        return None

    for module in (queue_api, billing_api):
        monkeypatch.setattr(module, "tenant_razorpay_keys", _no_keys)
        monkeypatch.setattr(module.ws_manager, "broadcast", _broadcast)

    async def _feature_ok(*_a, **_k):
        return None
    monkeypatch.setattr(queue_api, "ensure_feature_enabled", _feature_ok)

    async def _no_shift(*_a, **_k):  # A-16 shifts are tested in test_cash_shifts_a16
        return None
    monkeypatch.setattr(billing_api, "require_open_shift", _no_shift)


def _user(schema, role="billing_officer"):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _doctor(schema, fee):
    doctor_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr Bill', 'GM', :f)", d=doctor_id, u=uuid.uuid4(), f=fee))
    return doctor_id


def _patient(schema):
    patient_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Bill', 'male', '9000000014')",
               p=patient_id, u=f"BL-{uuid.uuid4().hex[:8]}"))
    return patient_id


def _walkin(schema, doctor_id, waive_fee=False, patient_id=None):
    patient_id = patient_id or _patient(schema)
    payload = QueueTokenCreate(patient_id=patient_id, doctor_id=doctor_id, queue_type="registration",
                               waive_fee=waive_fee, second_visit_reason="test")
    token = _run(_with_session(schema, lambda s: issue_token(payload, session=s, current_user=_user(schema, "receptionist"))))
    return token.visit_id, patient_id


def _add_lab(schema, visit_id, patient_id, tests, order_id=None):
    order_id = order_id or uuid.uuid4()

    async def go(s):
        bill = await create_lab_invoice_if_needed(s, order_id, visit_id, tests, patient_id, _user(schema, "lab_technician"))
        await s.commit()
        return bill.id
    return order_id, _run(_with_session(schema, go))


def _bills(schema, visit_id):
    return _run(_fetch(schema, "SELECT id, source, status, total, paid_amount, subtotal, discount, tax"
                               " FROM invoices WHERE visit_id = :v ORDER BY created_at", v=visit_id))


def test_registration_opens_the_visit_bill_with_a_consultation_line(tenant):
    doctor_id = _doctor(tenant, 500)
    _run(_exec(tenant, "INSERT INTO services (id, code, name, category, sac_hsn, gst_rate, is_active, doctor_id)"
                       " VALUES (gen_random_uuid(), :c, 'Consultation', 'consultation', '9993', 0, true, :d)",
               c=f"CONS-{doctor_id.hex[:8]}", d=doctor_id))
    visit_id, _ = _walkin(tenant, doctor_id)
    [bill] = _bills(tenant, visit_id)
    assert (bill["source"], bill["status"], bill["total"]) == ("visit", "draft", D("500.00"))
    [line] = _run(_fetch(tenant, "SELECT source, qty, rate, taxable_value, gst_rate, hsn_sac, service_id, total"
                                 " FROM invoice_lines WHERE invoice_id = :i", i=bill["id"]))
    assert (line["source"], line["rate"], line["total"], line["hsn_sac"]) == ("consultation", D("500.00"), D("500.00"), "9993")
    assert line["service_id"] is not None  # the doctor's tariff service (A-13)


def test_lab_lines_get_their_own_bill_and_a_paid_bill_reopens_for_the_balance(tenant):   # HMS-R070
    visit_id, patient_id = _walkin(tenant, _doctor(tenant, 400))
    [bill] = _bills(tenant, visit_id)
    _run(_with_session(tenant, lambda s: pay_invoice(bill["id"], InvoicePayment(payment_method="cash"),
                                                     session=s, current_user=_user(tenant))))
    assert _bills(tenant, visit_id)[0]["status"] == "paid"

    tests = [{"test": "CBC", "test_code": "CBC", "price": 250.0}, {"test": "TSH", "test_code": "TSH", "price": 300.5}]
    order_id, bill_id = _add_lab(tenant, visit_id, patient_id, tests)
    assert bill_id != bill["id"]
    _add_lab(tenant, visit_id, patient_id, tests, order_id=order_id)  # retry: not billed twice
    _run(_with_session(tenant, lambda s: pay_invoice(bill_id, InvoicePayment(payment_method="cash"),
                                                     session=s, current_user=_user(tenant))))
    assert _add_lab(tenant, visit_id, patient_id, [{"test": "LFT", "price": 100}])[1] == bill_id
    before, after = _bills(tenant, visit_id)
    assert (before["source"], before["status"], before["total"]) == ("visit", "paid", D("400.00"))
    assert (after["source"], after["status"], after["total"], after["paid_amount"]) == (
        "visit_lab", "partially_paid", D("650.50"), D("550.50"))
    lines = _run(_fetch(tenant, "SELECT source, total FROM invoice_lines WHERE invoice_id = :i ORDER BY line_no",
                        i=bill_id))
    assert [(r["source"], r["total"]) for r in lines] == [
        ("lab", D("250.00")), ("lab", D("300.50")), ("lab", D("100.00"))]

    paid = _run(_with_session(tenant, lambda s: pay_invoice(bill_id, InvoicePayment(payment_method="upi"),
                                                            session=s, current_user=_user(tenant))))
    assert paid.status == "paid"
    payments = _run(_fetch(tenant, "SELECT amount FROM payments WHERE invoice_id = :i ORDER BY paid_at", i=bill_id))
    assert [p["amount"] for p in payments] == [D("550.50"), D("100.00")]


def test_a_waived_follow_up_bill_stays_settled_when_lab_is_added(tenant):
    doctor_id = _doctor(tenant, 500)
    _, patient_id = _walkin(tenant, doctor_id)                       # A-17: a paid visit first, then the free revisit
    visit_id, _ = _walkin(tenant, doctor_id, waive_fee=True, patient_id=patient_id)
    [bill] = _bills(tenant, visit_id)
    assert (bill["status"], bill["total"], bill["discount"]) == ("paid", D("0.00"), D("500.00"))
    _add_lab(tenant, visit_id, patient_id, [{"test": "CBC", "price": 200}])
    before, lab = _bills(tenant, visit_id)
    assert (before["status"], before["total"]) == ("paid", D("0.00"))
    assert (lab["status"], lab["total"], lab["paid_amount"]) == ("draft", D("200.00"), D("0.00"))


def test_manual_charges_append_to_the_open_bill_with_service_gst(tenant):
    visit_id, _ = _walkin(tenant, _doctor(tenant, 300))
    service_id = uuid.uuid4()
    _run(_exec(tenant, "INSERT INTO services (id, code, name, category, sac_hsn, gst_rate, is_active)"
                       " VALUES (:i, :c, 'Nebulisation', 'procedure', '999312', 18, true)",
               i=service_id, c=f"PROC-{service_id.hex[:6]}"))
    payload = InvoiceCreate(visit_id=visit_id, discount=50, line_items=[
        LineItem(service_id=service_id, rate=D("200")),
        LineItem(description="Dressing kit", amount=D("100"), gst_rate=D("12")),
    ])
    # A-15: a discount needs a limit that covers it; a hospital admin has none
    bill = _run(_with_session(tenant, lambda s: create_invoice(payload, session=s, current_user=_user(tenant, "hospital_admin"))))
    assert len(_bills(tenant, visit_id)) == 1
    rows = _run(_fetch(tenant, "SELECT source, description, discount, taxable_value, gst_rate, cgst, sgst, total, hsn_sac"
                               " FROM invoice_lines WHERE invoice_id = :i ORDER BY line_no", i=bill.id))
    assert [r["source"] for r in rows] == ["consultation", "procedure", "other"]
    proc, kit = rows[1], rows[2]
    assert (proc["discount"], kit["discount"]) == (D("33.33"), D("16.67"))
    assert (proc["gst_rate"], proc["hsn_sac"], proc["cgst"], proc["sgst"]) == (D("18.00"), "999312", D("15.00"), D("15.00"))
    assert (kit["taxable_value"], kit["cgst"], kit["total"]) == (D("83.33"), D("5.00"), D("93.33"))
    [header] = _bills(tenant, visit_id)
    assert header["total"] == sum(r["total"] for r in rows) == D("590.00")
    assert header["total"] == header["subtotal"] - header["discount"] + header["tax"]

    with pytest.raises(HTTPException) as exc:
        _run(_with_session(tenant, lambda s: create_invoice(
            InvoiceCreate(visit_id=visit_id, tax=10, line_items=[LineItem(description="x", amount=D("1"))]),
            session=s, current_user=_user(tenant))))
    assert exc.value.status_code == 422


def test_visit_statement_and_lookup_prefer_the_visit_bill(tenant):
    visit_id, patient_id = _walkin(tenant, _doctor(tenant, 350))
    _add_lab(tenant, visit_id, patient_id, [{"test": "CBC", "price": 150}])
    statement = _run(_with_session(tenant, lambda s: get_visit_statement(visit_id, session=s, _=_user(tenant))))
    assert statement["total"] == D("500.00") and statement["balance"] == D("500.00")
    assert [len(i["lines"]) for i in statement["invoices"]] == [1, 1]
    assert statement["gst_summary"][0]["taxable_value"] == D("500.00")
    bill = _run(_with_session(tenant, lambda s: get_invoice_by_visit(visit_id, session=s, _=_user(tenant))))
    assert bill.source == "visit"


def test_only_one_open_visit_bill_per_visit(tenant):
    from sqlalchemy.exc import IntegrityError
    visit_id, _ = _walkin(tenant, _doctor(tenant, 100))
    with pytest.raises(IntegrityError):
        _run(_exec(tenant, "INSERT INTO invoices (id, visit_id, uhid, subtotal, discount, tax, total, paid_amount,"
                           " status, source, created_at, updated_at) SELECT gen_random_uuid(), id, uhid, 0, 0, 0, 0, 0,"
                           " 'draft', 'visit', now(), now() FROM visits WHERE id = :v", v=visit_id))


def test_concurrent_lab_billing_creates_one_visit_bill(tenant):
    import asyncio

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from tests.test_facilities_a06 import _engine

    visit_id = uuid.uuid4()
    patient_id = _patient(tenant)
    _run(_exec(tenant, "INSERT INTO visits (id, patient_id, uhid, status, facility_id)"
                       " SELECT :v, id, uhid, 'waiting_for_nurse', (SELECT id FROM facilities WHERE is_default)"
                       " FROM patients WHERE id = :p", v=visit_id, p=patient_id))

    async def go():
        engine = _engine(tenant)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def bill(tests):
            async with maker() as s:
                inv = await create_lab_invoice_if_needed(s, uuid.uuid4(), visit_id, tests, patient_id,
                                                         _user(tenant, "lab_technician"))
                await s.commit()
                return inv.id
        try:
            return await asyncio.gather(bill([{"test": "A", "price": 10}]), bill([{"test": "B", "price": 20}]))
        finally:
            await engine.dispose()

    ids = _run(go())
    assert ids[0] == ids[1]
    [bill] = _bills(tenant, visit_id)
    assert bill["total"] == D("30.00")


# ── migration ─────────────────────────────────────────────────────────────────

def test_migration_copies_existing_invoices_to_lines_and_is_reversible():
    schema = f"a14m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "0108")
        patient, visit, visit2 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        cons, lab, pharm, waived, manual = (uuid.uuid4() for _ in range(5))
        _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                           " VALUES (:p, 'MIG-1', 'M', 'G', 'male', '9000000099')", p=patient))
        _run(_exec(schema, "INSERT INTO visits (id, patient_id, uhid, status, facility_id) VALUES"
                           " (:v, :p, 'MIG-1', 'closed', (SELECT id FROM facilities WHERE is_default)),"
                           " (:v2, :p, 'MIG-1', 'closed', (SELECT id FROM facilities WHERE is_default))",
                   v=visit, v2=visit2, p=patient))
        ins = ("INSERT INTO invoices (id, visit_id, uhid, line_items, subtotal, discount, tax, total, paid_amount,"
               " status, source, created_at, updated_at) VALUES (:i, :v, 'MIG-1', CAST(:li AS jsonb), :s, :d, :t,"
               " :tot, :pa, :st, :src, now(), now())")
        _run(_exec(schema, ins, i=cons, v=visit, li='[{"description": "Consultation Fee", "amount": 500.0}]',
                   s=500, d=0, t=0, tot=500, pa=0, st="paid", src="consultation"))
        _run(_exec(schema, ins, i=lab, v=visit, li='[{"description": "CBC", "amount": 200.0},'
                   ' {"description": "TSH", "amount": 300.0}]', s=500, d=0, t=0, tot=500, pa=0, st="pending", src="lab"))
        _run(_exec(schema, ins, i=pharm, v=visit, li='[{"name": "Tab X", "qty": 2, "mrp": 105.0, "gst_pct": 5,'
                   ' "dis_pct": 0, "total": 210.0, "dispense_item_id": "' + str(uuid.uuid4()) + '"}]',
                   s=210, d=0, t=10.5, tot=210, pa=210, st="paid", src="pharmacy_dispense"))
        _run(_exec(schema, ins, i=waived, v=visit2, li='[{"description": "Follow-up (fee waived)", "amount": 0.0}]',
                   s=0, d=500, t=0, tot=0, pa=0, st="paid", src="consultation"))
        _run(_exec(schema, ins, i=manual, v=visit2, li='[{"description": "A", "amount": 100.0},'
                   ' {"description": "B", "amount": 50.0}]', s=150, d=30, t=12, tot=132, pa=0, st="cancelled",
                   src="consultation"))
        _alembic(schema, "upgrade", "head")

        headers = {r["id"]: r for r in _run(_fetch(schema, "SELECT id, source, total, paid_amount FROM invoices"))}
        assert headers[cons]["source"] == "visit" and headers[cons]["paid_amount"] == D("500.00")
        assert headers[waived]["source"] == "visit"
        assert headers[manual]["source"] == "consultation"  # cancelled: not a live visit bill
        sums = {r["invoice_id"]: r for r in _run(_fetch(schema, "SELECT invoice_id, count(*) AS n, sum(total) AS total,"
                                                                " sum(cgst + sgst) AS tax FROM invoice_lines"
                                                                " GROUP BY invoice_id"))}
        for inv in (cons, lab, pharm, waived, manual):
            assert sums[inv]["total"] == headers[inv]["total"], inv
        assert sums[lab]["n"] == 2 and sums[manual]["n"] == 3  # + the legacy tax line
        assert sums[pharm]["tax"] == D("10.00")              # 210 incl. 5 % → 200 + 5 + 5
        [w] = _run(_fetch(schema, "SELECT rate, discount, total FROM invoice_lines WHERE invoice_id = :i", i=waived))
        assert (w["rate"], w["discount"], w["total"]) == (D("500.00"), D("500.00"), D("0.00"))

        _alembic(schema, "downgrade", "0108")
        assert _run(_fetch(schema, "SELECT to_regclass('invoice_lines') AS t")) == [{"t": None}]
        assert {r["source"] for r in _run(_fetch(schema, "SELECT source FROM invoices"))} == {
            "consultation", "lab", "pharmacy_dispense"}
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
