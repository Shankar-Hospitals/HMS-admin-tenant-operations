"""HMS-R044: the pharmacy and the lab may have a payment account of their own. A bill belongs to one account; its order,
webhook and refund use that one, and the day-end report splits the money by account."""
import asyncio
import hashlib
import hmac
import json
import types
import uuid
from contextlib import contextmanager
from decimal import Decimal as D

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import billing as billing_api, integrations as integrations_api, pharmacy as pharmacy_api
from app.api.v1.billing import (
    create_invoice, get_visit_statement, list_credit_notes, refund_returned_by_hand, resend_pos_request, retry_refund,
    sync_razorpay_payment,
)
from app.api.v1.pharmacy import bill_pharmacy_dispense
from app.api.v1.tariff import read_billing_rules, save_billing_rules
from app.core import razorpay_service
from app.core.razorpay_service import RefundRefused
from app.db.engine import tenant_schema_var
from app.models.tenant.invoice import Invoice
from app.schemas.invoice import InvoiceCreate, PharmacyBillCreate, PharmacyLineItem, RefundByHand
from app.schemas.tariff import BillingRules
from app.services import payment_refunds
from app.services.invoice_payments import apply_payment
from app.services.lab_billing_service import create_lab_invoice_if_needed
from app.services.razorpay_keys import tenant_razorpay_keys
from app.services.tenant_integration_service import create_connection, enable_connection, rotate_secret, test_connection as try_keys
from app.worker.outbox_consumer import OutboxMessage
from tests.test_billing_carryovers_a50 import _bill, _call, _open, _pay, _pharmacy_bill, _user, tenant  # noqa: F401
from tests.test_billing_home_r009 import _day_end, _list
from tests.test_facilities_a06 import _alembic, _columns, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_money_screens_r042 import _credit
from tests.test_token_desk_r011_r012 import _doc, _issue, _refused

def _connect(t, provider, status="LIVE", **secrets):
    """A connection as the admin page makes it; its keys carry the provider's name."""
    async def go(s):
        made = await create_connection(
            session=s, tenant_id=t[2], provider=provider, environment="LIVE", capability="payment",
            public_configuration={"key_id": f"rzp_live_{provider}"},
            secrets={"key_secret": f"key-{provider}", "webhook_secret": f"hook-{provider}", **secrets})
        await s.commit()
        return made["endpoint_id"]
    endpoint = _call(t, go)
    _run(_exec(t[0], "UPDATE public.tenant_provider_connections SET status = :s WHERE tenant_id = :t AND provider = :p",
               s=status, t=t[2], p=provider))
    return endpoint


def _forget(t):
    for table in ("webhook_routes", "credential_versions", "connections"):
        _run(_exec(t[0], f"DELETE FROM public.tenant_provider_{table} WHERE tenant_id = :t", t=t[2]))
    _run(_exec(t[0], "DELETE FROM hospital_settings WHERE key = 'online_refunds'"))


@pytest.fixture(autouse=True)
def razorpay(monkeypatch, tenant):  # noqa: F811
    """Razorpay: remembers with which key each order was made; ``paid`` is what a sync finds."""
    state = types.SimpleNamespace(orders=[], sent=[], paid=None, refund=lambda **kw: f"rfnd_{uuid.uuid4().hex[:8]}")

    def order(**kw):
        state.orders.append(kw)
        return {"id": f"order_{uuid.uuid4().hex[:10]}"}

    async def nothing(*_a, **_k):
        return None

    async def broadcast(_tenant, _channel, payload):
        state.sent.append(payload)

    for module in (billing_api, pharmacy_api):
        monkeypatch.setattr(module, "create_razorpay_order", order)
        monkeypatch.setattr(module, "ensure_feature_enabled", nothing)
        monkeypatch.setattr(module.ws_manager, "broadcast", broadcast)
    monkeypatch.setattr(billing_api, "fetch_order_payments", lambda **kw: state.paid(**kw))
    monkeypatch.setattr(payment_refunds, "send_refund", lambda **kw: state.refund(**kw))
    _forget(tenant)
    token = tenant_schema_var.set(tenant[0])        # as the request does
    yield state
    tenant_schema_var.reset(token)
    _forget(tenant)


@contextmanager
def _sessions(t):
    engine = _engine(t[0])
    yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession), engine


def _row(t, bill):
    return _run(_fetch(t[0], "SELECT * FROM invoices WHERE id = :i", i=bill))[0]


def _refunds(t, bill):
    return _run(_fetch(t[0], "SELECT * FROM refunds WHERE invoice_id = :i ORDER BY amount DESC", i=bill))


def _tests(*prices):
    return [{"test_name": f"T{n}", "test_code": f"T{n}", "price": p} for n, p in enumerate(prices)]


def _lab(t, visit, order=None, prices=(200,)):
    async def go(s):
        bill = await create_lab_invoice_if_needed(s, order or uuid.uuid4(), visit, _tests(*prices), None, _user(t, "lab_technician"))
        await s.commit()
        return bill
    return _call(t, go)


def _resend(t, bill, role="billing_officer"):
    return _call(t, lambda s: resend_pos_request(bill, session=s, current_user=_user(t, role)))


def _hook(t, monkeypatch, endpoint, secret, event):
    body = json.dumps(event).encode()

    async def raw():
        return body
    request = types.SimpleNamespace(
        body=raw, headers={"X-Razorpay-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()})

    async def go():
        with _sessions(t) as (maker, engine):
            monkeypatch.setattr(integrations_api, "AsyncSessionLocal", maker)
            try:
                return await integrations_api.razorpay_webhook(endpoint, request)
            finally:
                await engine.dispose()
    return _run(go())


def _captured(order, amount, payment=None):
    return {"event": "payment.captured", "payload": {"payment": {"entity": {
        "id": payment or f"pay_{uuid.uuid4().hex[:10]}", "order_id": order, "amount": int(D(amount) * 100), "currency": "INR",
        "status": "captured", "method": "upi"}}}}


def _work(t, bill, attempts=1):
    """Let the worker handle the newest event of each refund of this bill."""
    async def go():
        with _sessions(t) as (maker, engine):
            rows = await _fetch(t[0], "SELECT DISTINCT ON (o.aggregate_id) o.* FROM outbox_events o JOIN refunds r ON r.id = o.aggregate_id WHERE"
                                      " o.event_type = 'refund.requested' AND r.invoice_id = :i ORDER BY o.aggregate_id, o.created_at DESC", i=bill)
            try:
                for r in rows:
                    await payment_refunds.OnlineRefunds(maker, max_attempts=3).handle(OutboxMessage(
                        r["id"], t[0], r["event_type"], r["aggregate_type"], r["aggregate_id"], r["payload"], attempts, r["created_at"]))
                return len(rows)
            finally:
                await engine.dispose()
    return _run(go())


def _paid_online(t, *amounts, account=None):
    """A visit bill settled by one or more online payments."""
    bill = _bill(t, sum(amounts))

    async def pay(s):
        invoice = await s.get(Invoice, bill)
        for amount in amounts:
            await apply_payment(s, invoice, amount=D(amount), payment_method="upi", gateway="razorpay", account=account,
                                transaction_reference=f"pay_{uuid.uuid4().hex[:12]}")
        await s.commit()
    _call(t, pay)
    return bill


def _automatic(t):
    _call(t, lambda s: save_billing_rules(BillingRules(online_refunds="automatic"), session=s, current_user=_user(t, "hospital_admin")))


def test_the_migration_keeps_old_rows_and_can_be_undone():
    schema = f"r044_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "0145")
        assert {"account", "payment_id", "gateway_refund_id", "failure"} <= set(_run(_columns(schema, "refunds")))
        _alembic(schema, "downgrade", "0144")
        assert "payment_account" not in _run(_columns(schema, "invoices"))
        assert not {"account", "payment_id"} & set(_run(_columns(schema, "refunds")))
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))


# ── which account ─────────────────────────────────────────────────────────────

def test_each_account_has_its_own_keys_and_a_missing_one_is_not_replaced(tenant):  # noqa: F811
    _connect(tenant, "razorpay")
    _connect(tenant, "razorpay_lab", key_secret="lab-only")
    def keys(account):
        return _call(tenant, lambda s: tenant_razorpay_keys(s, tenant[0], account))
    assert (keys("hospital").key_id, keys("hospital").key_secret) == ("rzp_live_razorpay", "key-razorpay")
    assert keys("lab").key_secret == "lab-only"
    assert keys("pharmacy") is None


def _pharmacy_order(t):
    async def setup(s):
        dispense, invoice, queue = await _pharmacy_bill(s, t, billing_status="PENDING")
        await s.delete(await s.get(Invoice, invoice.id))
        dispense.invoice_id = None
        await s.commit()
        return queue
    return _call(t, setup)


def _incomplete(t, provider):
    _connect(t, provider)
    _run(_exec(t[0], "UPDATE public.tenant_provider_connections SET public_configuration = '{}'::jsonb"
                     " WHERE tenant_id = :t AND provider = :p", t=t[2], p=provider))


def test_an_enabled_but_incomplete_pharmacy_account_stops_the_online_bill(tenant):  # noqa: F811
    _connect(tenant, "razorpay")
    _incomplete(tenant, "razorpay_pharmacy")
    queue = _pharmacy_order(tenant)
    payload = PharmacyBillCreate(payment_method="online", line_items=[PharmacyLineItem(name="Tab A", qty=1, mrp=56)])
    with pytest.raises(HTTPException) as err:
        _call(tenant, lambda s: bill_pharmacy_dispense(queue.id, payload, session=s, current_user=_user(tenant, "pharmacist")))
    assert err.value.status_code == 409 and "not configured" in err.value.detail


def test_a_pharmacy_payment_and_its_refund_stay_in_the_pharmacy_account(tenant, razorpay, monkeypatch):  # noqa: F811
    hospital, pharmacy = _connect(tenant, "razorpay"), _connect(tenant, "razorpay_pharmacy")
    async def setup(s):
        _, invoice, _ = await _pharmacy_bill(s, tenant)
        await s.commit()
        return invoice.id
    bill = _call(tenant, setup)
    _run(_exec(tenant[0], "UPDATE invoices SET status = 'pending', paid_amount = 0, razorpay_order_id = NULL, pharmacy_dispense_id = NULL"
                          " WHERE id = :i", i=bill))
    _run(_exec(tenant[0], "DELETE FROM payments WHERE invoice_id = :i", i=bill))
    order = _resend(tenant, bill).razorpay_order_id
    assert razorpay.orders[0]["key_id"] == razorpay.sent[0]["razorpay_key_id"] == "rzp_live_razorpay_pharmacy"
    assert _row(tenant, bill)["payment_account"] == "pharmacy"

    total = _row(tenant, bill)["total"]
    event = _captured(order, total)
    # Signed with the hospital's secret, or sent to the hospital's address: not this account's payment.
    assert "signature" in _refused(lambda: _hook(tenant, monkeypatch, pharmacy, "hook-razorpay", event), 400)
    assert "not linked" in _refused(lambda: _hook(tenant, monkeypatch, hospital, "hook-razorpay", event), 400)
    assert _row(tenant, bill)["paid_amount"] == 0
    assert _hook(tenant, monkeypatch, pharmacy, "hook-razorpay_pharmacy", event) == {"status": "processed"}
    assert _hook(tenant, monkeypatch, pharmacy, "hook-razorpay_pharmacy", event) == {"status": "idempotent"}
    [paid] = _run(_fetch(tenant[0], "SELECT * FROM payments WHERE invoice_id = :i", i=bill))
    assert (paid["account"], paid["amount"]) == ("pharmacy", total)

    _automatic(tenant)
    calls = []
    razorpay.refund = lambda **kw: calls.append(kw) or "rfnd_1"
    admin = _user(tenant, "hospital_admin")
    _credit(tenant, bill, admin)
    assert _refunds(tenant, bill)[0]["status"] == "pending" and not calls       # after the credit note is saved, by the worker
    _work(tenant, bill)
    [call] = calls
    assert (call["payment_id"], call["amount_paise"], call["key_id"]) == (
        paid["transaction_reference"], int(total * 100), "rzp_live_razorpay_pharmacy")
    [refund] = _refunds(tenant, bill)
    assert (refund["status"], refund["account"], refund["gateway_refund_id"], refund["payment_id"]) == ("completed", "pharmacy", "rfnd_1", paid["id"])
    _work(tenant, bill)     # delivered twice
    assert len(calls) == 1


def test_a_sync_uses_the_account_of_the_order_also_when_the_set_up_changed(tenant, razorpay):  # noqa: F811
    _connect(tenant, "razorpay")
    visit = _issue(tenant, _doc(tenant)).visit_id
    lab = _lab(tenant, visit)
    _resend(tenant, lab.id)
    _connect(tenant, "razorpay_lab")
    asked = []
    razorpay.paid = lambda **kw: asked.append(kw) or {"id": f"pay_{uuid.uuid4().hex[:8]}", "amount": int(lab.total * 100), "method": "upi"}
    done = _call(tenant, lambda s: sync_razorpay_payment(lab.id, session=s, current_user=_user(tenant, "receptionist")))
    assert done.status == "paid" and asked[0]["key_id"] == "rzp_live_razorpay"


# ── lab bill ──────────────────────────────────────────────────────────────────

def test_lab_charges_get_their_own_bill_with_or_without_a_lab_account(tenant):  # noqa: F811
    visit, order = _issue(tenant, _doc(tenant, 500)).visit_id, uuid.uuid4()
    first = _lab(tenant, visit, order)
    assert first.source == "visit_lab"      # HMS-R070
    [main] = [r["id"] for r in _run(_fetch(tenant[0], "SELECT id FROM invoices WHERE visit_id = :v AND source = 'visit'", v=visit))]
    # As it was before HMS-R070: the lab's charges are on the visit's bill.
    _run(_exec(tenant[0], "UPDATE invoice_lines SET invoice_id = :m, line_no = 9 WHERE invoice_id = :i", m=main, i=first.id))
    _run(_exec(tenant[0], "DELETE FROM invoices WHERE id = :i", i=first.id))
    _run(_exec(tenant[0], "UPDATE invoices SET total = 700, subtotal = 700 WHERE id = :i", i=main))
    _connect(tenant, "razorpay_lab")
    assert _lab(tenant, visit, order).id == main        # billed before: not again
    second = _lab(tenant, visit, prices=(300,))
    assert (second.source, second.total) == ("visit_lab", D("300.00"))
    third = _lab(tenant, visit, prices=(50,))
    assert (third.id, third.total) == (second.id, D("350.00"))
    statement = _call(tenant, lambda s: get_visit_statement(visit, session=s, _=_user(tenant)))
    assert [(i["source"], i["total"]) for i in statement["invoices"]] == [("visit", D("700.00")), ("visit_lab", D("350.00"))]


def _service(t, category, price):
    from tests.test_tariff_screens_r043 import _set, _today
    from app.api.v1 import tariff as api
    from app.schemas.tariff import ServiceCreate
    code = f"S{uuid.uuid4().hex[:7]}".upper()
    service = _call(t, lambda s: api.create_service(ServiceCreate(code=code, name=code, category=category, gst_rate=D("0")),
                                                    session=s, current_user=_user(t, "hospital_admin")))
    _set(t, service.id, price, _today(t))
    return service.id


def test_a_mixed_bill_is_split_and_the_discount_with_it(tenant):  # noqa: F811
    procedure, lab_test = _service(tenant, "procedure", 300), _service(tenant, "lab", 100)
    visit = _issue(tenant, _doc(tenant, 500)).visit_id
    def charge(discount=0):
        return _call(tenant, lambda s: create_invoice(InvoiceCreate(
            visit_id=visit, line_items=[{"service_id": procedure}, {"service_id": lab_test}], discount=discount),
            session=s, current_user=_user(tenant, "hospital_admin")))
    one = charge()
    assert (one.source, one.total) == ("visit", D("800.00")) and _row(tenant, one.lab_bill_id)["total"] == D("100.00")
    _connect(tenant, "razorpay_lab")
    two = charge(40)
    assert two.id == one.id and two.total == D("800.00") + D("270.00") and two.lab_bill_id == one.lab_bill_id
    lab = _row(tenant, two.lab_bill_id)
    assert (lab["source"], lab["total"], lab["discount"]) == ("visit_lab", D("190.00"), D("10.00"))


def test_two_lab_orders_at_the_same_moment_make_one_lab_bill(tenant):  # noqa: F811
    _connect(tenant, "razorpay_lab")
    visit = _issue(tenant, _doc(tenant)).visit_id

    async def go():
        with _sessions(tenant) as (maker, engine):
            async def one():
                async with maker() as s:
                    await create_lab_invoice_if_needed(s, uuid.uuid4(), visit, _tests(100), None, _user(tenant, "lab_technician"))
                    await s.commit()
            await asyncio.gather(*(one() for _ in range(4)))
            await engine.dispose()
    _run(go())
    bills = _run(_fetch(tenant[0], "SELECT total FROM invoices WHERE visit_id = :v AND source = 'visit_lab'", v=visit))
    assert bills == [{"total": D("400.00")}]


# ── the order made from the bill page ─────────────────────────────────────────

def test_the_kiosk_gets_a_new_order_when_the_old_one_is_paid_and_money_is_owed(tenant, razorpay, monkeypatch):  # noqa: F811
    endpoint = _connect(tenant, "razorpay")
    visit = _issue(tenant, _doc(tenant, 500)).visit_id
    [bill] = [r["id"] for r in _run(_fetch(tenant[0], "SELECT id FROM invoices WHERE visit_id = :v", v=visit))]
    first = _resend(tenant, bill).razorpay_order_id
    assert _resend(tenant, bill).razorpay_order_id == first and len(razorpay.orders) == 1
    event = _captured(first, 500)
    _hook(tenant, monkeypatch, endpoint, "hook-razorpay", event)
    assert "already paid" in _refused(lambda: _resend(tenant, bill), 400)
    _call(tenant, lambda s: create_invoice(InvoiceCreate(visit_id=visit, line_items=[{"description": "Dressing", "amount": 200}]),
                                           session=s, current_user=_user(tenant, "hospital_admin")))   # 200 more on the same bill
    second = _resend(tenant, bill).razorpay_order_id
    assert second != first and razorpay.orders[1]["amount_rupees"] == 200.0
    # Razorpay repeats the first payment's message: it is known, although the bill has another order now.
    assert _hook(tenant, monkeypatch, endpoint, "hook-razorpay", event) == {"status": "idempotent"}
    _hook(tenant, monkeypatch, endpoint, "hook-razorpay", _captured(second, 200))
    assert _row(tenant, bill)["status"] == "paid"


def test_two_clicks_make_one_order(tenant, razorpay):  # noqa: F811
    _connect(tenant, "razorpay")
    bill = _bill(tenant, 500)

    async def go():
        with _sessions(tenant) as (maker, engine):
            async def one():
                async with maker() as s:
                    return (await resend_pos_request(bill, session=s, current_user=_user(tenant))).razorpay_order_id
            try:
                return await asyncio.gather(one(), one())
            finally:
                await engine.dispose()
    a, b = _run(go())
    assert a == b and len(razorpay.orders) == 1


# ── refunds ───────────────────────────────────────────────────────────────────

def test_by_default_an_online_refund_is_only_recorded(tenant, razorpay):  # noqa: F811
    rules = _call(tenant, lambda s: read_billing_rules(session=s, _={}))
    assert (rules.typed_charges, rules.online_refunds) == ("billing", "manual")
    bill = _paid_online(tenant, 500)
    _credit(tenant, bill, _user(tenant))
    assert [r["status"] for r in _refunds(tenant, bill)] == ["completed"] and _work(tenant, bill) == 0


def test_one_rule_can_be_saved_without_changing_the_other(tenant):  # noqa: F811
    _automatic(tenant)
    rules = _call(tenant, lambda s: read_billing_rules(session=s, _={}))
    assert (rules.typed_charges, rules.online_refunds) == ("billing", "automatic")


def test_a_refund_larger_than_one_payment_is_spread_over_several(tenant, razorpay):  # noqa: F811
    _connect(tenant, "razorpay")
    _automatic(tenant)
    bill = _paid_online(tenant, 300, 200)
    note = _credit(tenant, bill, _user(tenant))
    assert note["refund_amount"] == D("500.00")
    assert sorted(r.amount for r in note["refunds"]) == [D("200.00"), D("300.00")]
    sent = []
    razorpay.refund = lambda **kw: sent.append((kw["payment_id"], kw["amount_paise"])) or f"rfnd_{len(sent)}"
    _work(tenant, bill)
    payments = _run(_fetch(tenant[0], "SELECT transaction_reference AS r, amount FROM payments WHERE invoice_id = :i", i=bill))
    assert sorted(sent) == sorted((p["r"], int(p["amount"] * 100)) for p in payments)


def test_later_parts_never_exceed_what_a_payment_took(tenant):  # noqa: F811
    bill = _paid_online(tenant, 300, 200)
    [line] = _run(_fetch(tenant[0], "SELECT id FROM invoice_lines WHERE invoice_id = :i", i=bill))
    for amount in (250, 150, 100):
        _credit(tenant, bill, _user(tenant), lines=[{"invoice_line_id": line["id"], "amount": D(amount)}])
    per = _run(_fetch(tenant[0], "SELECT p.amount, sum(r.amount) AS back FROM payments p JOIN refunds r ON r.payment_id = p.id"
                                 " WHERE p.invoice_id = :i GROUP BY p.id, p.amount", i=bill))
    assert len(per) == 2 and all(r["amount"] == r["back"] for r in per)


def test_a_refused_refund_waits_on_the_billing_home_and_can_be_sent_again(tenant, razorpay):  # noqa: F811
    _connect(tenant, "razorpay")
    _automatic(tenant)
    bill = _paid_online(tenant, 500)
    _credit(tenant, bill, _user(tenant))
    rounds = []

    def refuse(**kw):
        rounds.append(kw["attempt"])
        raise RefundRefused("Your account does not have enough balance")
    razorpay.refund = refuse
    _work(tenant, bill)
    [refund] = _refunds(tenant, bill)
    assert refund["status"] == "failed" and "enough balance" in refund["failure"]
    [row] = [i for i in _list(tenant, state="to_refund") if i.id == bill]
    assert row.refund_failed
    accounts = {a["account"]: a for a in _day_end(tenant)["accounts"]}
    before = accounts["hospital"]["refunded"]

    officer = _user(tenant)
    razorpay.refund = lambda **kw: rounds.append(kw["attempt"]) or "rfnd_ok"
    _call(tenant, lambda s: retry_refund(refund["id"], session=s, current_user=officer))
    _refused(lambda: _call(tenant, lambda s: retry_refund(refund["id"], session=s, current_user=officer)), 409)
    _work(tenant, bill)
    assert _refunds(tenant, bill)[0]["status"] == "completed" and len(set(rounds)) == 2
    assert bill not in [i.id for i in _list(tenant, state="to_refund")]
    assert {a["account"]: a for a in _day_end(tenant)["accounts"]}["hospital"]["refunded"] == before + D("500.00")


def test_no_answer_is_tried_again_and_then_reported(tenant, razorpay):  # noqa: F811
    _connect(tenant, "razorpay")
    _automatic(tenant)
    bill = _paid_online(tenant, 500)
    _credit(tenant, bill, _user(tenant))

    def silent(**kw):
        raise ConnectionError("timed out")
    razorpay.refund = silent
    with pytest.raises(ConnectionError):
        _work(tenant, bill)
    assert _refunds(tenant, bill)[0]["status"] == "pending"
    with pytest.raises(ConnectionError):
        _work(tenant, bill, attempts=3)
    [refund] = _refunds(tenant, bill)
    assert refund["status"] == "failed" and "Look in Razorpay" in refund["failure"]
    done = _call(tenant, lambda s: refund_returned_by_hand(refund["id"], RefundByHand(note="returned in Razorpay"), session=s,
                                                           current_user=_user(tenant)))
    assert (done.status, done.failure) == ("completed", None)
    [log] = _run(_fetch(tenant[0], "SELECT reason FROM audit_logs WHERE action = 'REFUND_BY_HAND' AND resource_id = :i", i=str(refund["id"])))
    assert log["reason"] == "returned in Razorpay"


def test_a_refund_whose_account_is_gone_fails_and_never_uses_another(tenant, razorpay):  # noqa: F811
    _connect(tenant, "razorpay")
    _automatic(tenant)
    bill = _paid_online(tenant, 500, account="pharmacy")
    _credit(tenant, bill, _user(tenant))
    razorpay.refund = lambda **kw: pytest.fail("sent through another account")
    _work(tenant, bill)
    assert "not connected" in _refunds(tenant, bill)[0]["failure"]


def test_razorpay_can_report_later_that_a_refund_failed(tenant, razorpay, monkeypatch):  # noqa: F811
    hospital, pharmacy = _connect(tenant, "razorpay"), _connect(tenant, "razorpay_pharmacy")
    _automatic(tenant)
    bill = _paid_online(tenant, 500)
    _credit(tenant, bill, _user(tenant))
    gateway_id = f"rfnd_{uuid.uuid4().hex[:8]}"
    razorpay.refund = lambda **kw: gateway_id
    _work(tenant, bill)
    event = {"event": "refund.failed", "payload": {"refund": {"entity": {"id": gateway_id, "receipt": None}}}}
    assert _hook(tenant, monkeypatch, pharmacy, "hook-razorpay_pharmacy", event) == {"status": "ignored"}
    assert _hook(tenant, monkeypatch, hospital, "hook-razorpay", event) == {"status": "processed"}
    assert _hook(tenant, monkeypatch, hospital, "hook-razorpay", event) == {"status": "ignored"}
    [note] = _call(tenant, lambda s: list_credit_notes(bill, session=s, _={}))
    assert [r.status for r in note["refunds"]] == ["failed"]


def _client(monkeypatch, refunds, refund):
    import razorpay as sdk
    made = []

    def post(payment_id, data, **kw):
        made.append((data, kw))
        return refund(data)
    payment = types.SimpleNamespace(refund=post, fetch_multiple_refund=lambda *_a, **_k: {"items": refunds})
    monkeypatch.setattr(sdk, "Client", lambda auth: types.SimpleNamespace(payment=payment))
    return made


def _send(ref="a" * 32, attempt="abc1234"):
    return razorpay_service.send_refund(payment_id="pay_1", amount_paise=5000, refund_ref=ref, attempt=attempt, key_id="k", key_secret="s")


def test_what_is_sent_to_razorpay(monkeypatch):
    from razorpay.errors import BadRequestError
    ref = "a" * 32
    made = _client(monkeypatch, [], lambda data: {"id": "rfnd_1", "status": "processed"})
    assert _send() == "rfnd_1"
    [(data, options)] = made
    assert data == {"amount": 5000, "speed": "normal", "receipt": f"{ref}-abc1234"} and len(data["receipt"]) == 40
    assert options["headers"]["X-Refund-Idempotency"] == data["receipt"]
    # Made before, although its answer was lost: found, not sent again. One that failed does not count.
    made = _client(monkeypatch, [{"id": "rfnd_0", "receipt": f"{ref}-0000000", "status": "processed"}], None)
    assert _send() == "rfnd_0" and not made
    made = _client(monkeypatch, [{"id": "rfnd_0", "receipt": f"{ref}-0000000", "status": "failed"}], lambda data: {"id": "rfnd_2"})
    assert _send() == "rfnd_2"

    def bad(text):
        def raise_(_data):
            raise BadRequestError(text)
        return raise_
    _client(monkeypatch, [], bad("The payment has been fully refunded already"))
    with pytest.raises(RefundRefused, match="fully refunded"):
        _send()
    _client(monkeypatch, [], bad("Request with this key is in progress"))
    with pytest.raises(RuntimeError):
        _send()


# ── reports and set-up ────────────────────────────────────────────────────────

def test_the_day_end_report_splits_money_by_account(tenant):  # noqa: F811
    def money():
        return {a["account"]: (a["collected"], a["collected_online"], a["net"]) for a in _day_end(tenant)["accounts"]}
    before = money()
    _connect(tenant, "razorpay_lab")
    cashier = _user(tenant)
    _open(tenant, cashier)
    visit = _issue(tenant, _doc(tenant, 500)).visit_id
    _pay(tenant, _lab(tenant, visit, prices=(300,)).id, cashier)        # cash for the lab's bill counts for the lab
    _paid_online(tenant, 700)
    after = money()
    def grown(name):
        return tuple(a - b for a, b in zip(after[name], before.get(name, (D(0),) * 3)))
    assert grown("lab") == (D("300.00"), D("0.00"), D("300.00"))
    assert grown("hospital") == (D("700.00"), D("700.00"), D("700.00"))


def test_a_live_account_needs_a_passed_test_of_its_present_keys(tenant, monkeypatch):  # noqa: F811
    _connect(tenant, "razorpay_lab", status="DISABLED")
    at = {"session": None, "tenant_id": tenant[2], "provider": "razorpay_lab", "environment": "LIVE"}
    def call(fn, **kw):
        return _call(tenant, lambda s: fn(**{**at, "session": s, **kw}))
    def test():
        return call(try_keys, credential_type="payment", secret=None)
    with pytest.raises(ValueError, match="connection test"):
        call(enable_connection)
    monkeypatch.setattr(razorpay_service, "check_keys", lambda **_: "Razorpay did not accept these keys")
    assert (test()["success"], test()["error"]) == (False, "Razorpay did not accept these keys")
    with pytest.raises(ValueError):
        call(enable_connection)
    seen = []
    monkeypatch.setattr(razorpay_service, "check_keys", lambda **kw: seen.append(kw))
    assert test()["success"] and seen == [{"key_id": "rzp_live_razorpay_lab", "key_secret": "key-razorpay_lab"}]
    call(rotate_secret, credential_type="key_secret", secret="new")
    with pytest.raises(ValueError):
        call(enable_connection)         # the new secret was not tested
    test()
    assert call(enable_connection)["status"] == "LIVE" and seen[-1]["key_secret"] == "new"
