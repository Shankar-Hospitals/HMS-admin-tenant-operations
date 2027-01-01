"""HMS-R047 (A-24), second part: paying while booking online. The money waits without a bill, goes on the visit's bill at
check-in, and what no bill takes goes back."""
import asyncio
import hashlib
import hmac
import json
import types
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from app.api.v1 import appointments as appointments_api
from app.core.razorpay_service import RefundRefused
from app.services import prepayments
from tests.test_facilities_a06 import _alembic, _exec, _fetch, _run
from tests.test_online_booking_r047 import _at, _day, _doctor, _hold, _ok, _phone, _rules, _scenario, _url, h, hospitals  # noqa: F401
from tests.test_public_field_api_a08 import _add_patient, _add_user, _bearer, _sign_in, _staff_login


def _connect(t, provider="razorpay"):
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.services.tenant_integration_service import create_connection
    from tests.test_facilities_a06 import _engine

    async def go():
        engine = _engine(t["schema"])
        async with AsyncSession(engine) as s:
            made = await create_connection(
                session=s, tenant_id=t["id"], provider=provider, environment="LIVE", capability="payment",
                public_configuration={"key_id": f"rzp_live_{provider}"}, secrets={"key_secret": "key", "webhook_secret": "hook"})
            await s.commit()
        await engine.dispose()
        return made["endpoint_id"]
    endpoint = _run(go())
    _run(_exec("public", "UPDATE tenant_provider_connections SET status = 'LIVE' WHERE tenant_id = :t", t=t["id"]))
    return endpoint


@pytest.fixture(scope="module")
def paying(hospitals):  # noqa: F811
    t = hospitals[0]
    for feature in ("billing", "razorpay", "opd_queue"):
        _run(_exec("public", "INSERT INTO tenant_features (id, tenant_id, feature, enabled) VALUES (:i, :t, :f, true) ON CONFLICT DO NOTHING",
                   i=uuid.uuid4(), t=t["id"], f=feature))
    t["hook"] = _connect(t)
    t["billing"] = _run(_add_user(t, "billing_officer"))
    yield t
    for table in ("webhook_routes", "credential_versions", "connections"):
        _run(_exec("public", f"DELETE FROM public.tenant_provider_{table} WHERE tenant_id = :t", t=t["id"]))


@pytest.fixture
def p(paying, monkeypatch):
    """A hospital where patients may pay while booking, and a stand-in for Razorpay."""
    _rules(paying["schema"], pay_online="optional")
    _run(_exec(paying["schema"], "DELETE FROM hospital_settings WHERE key = 'online_refunds'"))
    rz = types.SimpleNamespace(orders=[], paid={}, sent=[], refuse=None, pos=[])

    def order(**kw):
        rz.orders.append(kw)
        return {"id": f"order_{uuid.uuid4().hex[:10]}"}

    def refund(**kw):
        if rz.refuse:
            raise RefundRefused(rz.refuse)
        rz.sent.append(kw)
        return f"rfnd_{uuid.uuid4().hex[:8]}"

    monkeypatch.setattr(prepayments, "create_razorpay_order", order)
    monkeypatch.setattr(prepayments, "fetch_order_payments", lambda *, order_id, **_: rz.paid.get(order_id))
    monkeypatch.setattr(prepayments, "send_refund", refund)
    monkeypatch.setattr(appointments_api, "create_razorpay_order", lambda **kw: rz.pos.append(kw))
    return types.SimpleNamespace(t=paying, rz=rz, schema=paying["schema"])


def _payment(order, rupees, **other):
    return {"id": f"pay_{uuid.uuid4().hex[:10]}", "order_id": order, "amount": int(D(rupees) * 100), "currency": "INR",
            "status": "captured", "method": "upi"} | other


async def _tell(client, p, event, secret="hook", **entities):
    body = json.dumps({"event": event, "payload": {k: {"entity": v} for k, v in entities.items()}}).encode()
    return await client.post(f"/api/v1/integrations/webhooks/razorpay/{p.t['hook']}", content=body,
                             headers={"X-Razorpay-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()})


async def _setup(client, p, fee=500, hour=10):
    phone = _phone()
    doctor, patient = await asyncio.to_thread(_doctor, p.schema, fee=fee), await asyncio.to_thread(_add_patient, p.schema, "Payer", phone)
    auth = _bearer((await _sign_in(client, p.t, phone))["access_token"])
    held = await _ok(await _hold(client, p.t, auth, patient, doctor, _at(_day(), hour)), 201)
    me = types.SimpleNamespace(auth=auth, held=held, id=held["id"], doctor=doctor, patient=patient)

    async def post(path, **body):
        return await client.post(_url(p.t, f"me/appointments/{me.id}/{path}"), headers=auth, json=body)
    me.post = post
    return me


async def _pay(client, p, me, rupees=500, **other):
    order = await _ok(await me.post("payment"))
    payment = _payment(order["order_id"], rupees, **other)
    return order, payment, await _tell(client, p, "payment.captured", payment=payment)


async def _row(p, me):
    rows = await _fetch(p.schema, "SELECT * FROM appointment_prepayments WHERE appointment_id = :a", a=uuid.UUID(me.id))
    return rows[0] if rows else None


async def _desk(client, p, me, **body):
    return await _ok(await client.post(f"/api/v1/appointments/{me.id}/checkin", json=body,
                                       headers=_bearer(await _staff_login(client, p.t["desk"]))))


async def _mine(client, p, me):
    lists = await _ok(await client.get(_url(p.t, "me/appointments"), headers=me.auth))
    return next(a for a in lists["upcoming"] + lists["past"] if a["id"] == me.id)


async def _work(p):
    """The worker handles everything that waits, as in production: both handlers of a cancellation run."""
    from app.db.engine import AsyncSessionLocal
    from app.worker.runner import Worker
    consumer = Worker(session_factory=AsyncSessionLocal).consumer
    while await consumer.process_tenant(p.schema):
        pass


# ── from paying to the bill ──────────────────────────────────────────────────

def test_paid_while_booking_is_on_the_bill_at_check_in(p):
    async def go(client):
        assert (await _ok(await client.get(_url(p.t, "booking"))))["pay_online"] == "optional"
        me = await _setup(client, p)
        assert D(me.held["to_pay"]) == 500 and me.held["paid_online"] is None
        order = await _ok(await me.post("payment"))
        assert (order["key_id"], order["amount_paise"], order["currency"]) == ("rzp_live_razorpay", 50000, "INR")
        again = await _ok(await me.post("payment"))
        assert 600 < order.pop("hold_seconds_left") <= 900 and again.pop("hold_seconds_left") > 600    # time to pay
        assert again == order and len(p.rz.orders) == 1           # asking again cannot charge twice
        assert "key_secret" not in json.dumps(order) and p.rz.orders[0]["notes"]["appointment_id"] == me.id

        payment = _payment(order["order_id"], 500)
        assert (await _tell(client, p, "payment.captured", secret="wrong", payment=payment)).status_code == 400
        assert (await _tell(client, p, "payment.captured", payment=payment | {"amount": 100})).status_code == 400
        assert (await _row(p, me))["status"] == "created"
        assert await _ok(await _tell(client, p, "payment.captured", payment=payment)) == {"status": "processed"}
        assert await _ok(await _tell(client, p, "payment.captured", payment=payment)) == {"status": "idempotent"}
        seen = await _mine(client, p, me)
        assert (seen["status"], seen["paid_online"], seen["to_pay"], seen["to_return"]) == ("scheduled", "500.00", None, None)
        assert (await me.post("payment")).status_code == 409
        sent = await _fetch(p.schema, "SELECT template_key FROM notifications WHERE appointment_id = :a", a=uuid.UUID(me.id))
        assert [n["template_key"] for n in sent] == ["appt_confirmed"]

        done = await _desk(client, p, me)
        assert done["needs_payment"] is False and p.rz.pos == []                                # nothing is asked at the counter
        [bill] = await _fetch(p.schema, "SELECT * FROM invoices WHERE visit_id = :v", v=uuid.UUID(done["visit_id"]))
        assert (bill["status"], bill["paid_amount"], bill["total"]) == ("paid", D("500.00"), D("500.00"))
        [paid] = await _fetch(p.schema, "SELECT * FROM payments WHERE invoice_id = :i", i=bill["id"])
        assert (paid["transaction_reference"], paid["gateway"], paid["account"], paid["payment_method"]) == (payment["id"], "razorpay", "hospital", "upi")
        row = await _row(p, me)
        assert (row["status"], row["used_amount"], row["invoice_id"], paid["paid_at"]) == ("used", D("500.00"), bill["id"], row["paid_at"])
        assert await _ok(await _tell(client, p, "payment.captured", payment=payment)) == {"status": "idempotent"}
    _scenario(go)


def test_the_page_is_never_believed_and_a_lost_webhook_is_made_good(p):
    async def go(client):
        me = await _setup(client, p)
        order = await _ok(await me.post("payment"))
        assert (await _ok(await me.post("payment/check")))["status"] == "held"                 # Razorpay knows of no payment
        p.rz.paid[order["order_id"]] = _payment(order["order_id"], 500, status="authorized")
        assert (await _ok(await me.post("payment/check")))["status"] == "held"
        p.rz.paid[order["order_id"]] = _payment(order["order_id"], 500)
        seen = await _ok(await me.post("payment/check"))
        assert (seen["status"], seen["paid_online"]) == ("scheduled", "500.00")

        closed = await _setup(client, p, hour=11)                                               # the patient closed the page
        order = await _ok(await closed.post("payment"))
        p.rz.paid[order["order_id"]] = _payment(order["order_id"], 500)
        from app.db.engine import AsyncSessionLocal
        job = prepayments.Prepayments(AsyncSessionLocal)
        assert await job.check_orders(p.schema) == 0                                            # too early to ask
        assert await job.check_orders(p.schema, datetime.now(timezone.utc) + timedelta(minutes=4)) == 1
        assert (await _mine(client, p, closed))["status"] == "scheduled"
    _scenario(go)


def test_one_phone_cannot_pay_or_look_for_another(p):
    async def go(client):
        me, other = await _setup(client, p), await _setup(client, p, hour=11)
        for path in ("payment", "payment/check"):
            r = await client.post(_url(p.t, f"me/appointments/{me.id}/{path}"), headers=other.auth, json={})
            assert r.status_code == 404
            assert (await client.post(_url(p.t, f"me/appointments/{me.id}/{path}"), json={})).status_code == 401
        assert p.rz.orders == []
    _scenario(go)


# ── the hospital's choice ────────────────────────────────────────────────────

def test_the_fee_can_be_required(p):
    async def go(client):
        me = await _setup(client, p)
        assert (await _ok(await me.post("confirm")))["status"] == "scheduled"                   # optional: booked without paying
        assert (await me.post("payment")).status_code == 409                                    # then it is paid at the hospital

        await asyncio.to_thread(_rules, p.schema, pay_online="required")
        must = await _setup(client, p)
        refused = await must.post("confirm")
        assert refused.status_code == 409 and "pay the fee" in refused.json()["detail"]
        _, _, told = await _pay(client, p, must)
        assert told.status_code == 200 and (await _mine(client, p, must))["status"] == "scheduled"
        free = await _setup(client, p, fee=0)                                                    # nothing to pay: booked as before
        assert free.held["to_pay"] is None and (await free.post("payment")).status_code == 409
        assert (await _ok(await free.post("confirm")))["status"] == "scheduled"
    _scenario(go)


@pytest.mark.parametrize("missing", ["off", "account", "feature"])
def test_without_a_working_account_booking_goes_on_as_before(p, missing):
    async def switch(on):
        if missing == "account":
            await _exec("public", "UPDATE tenant_provider_connections SET status = :s WHERE tenant_id = :t", s="LIVE" if on else "DISABLED", t=p.t["id"])
        if missing == "feature":
            from app.core.redis_client import invalidate_feature_cache
            await _exec("public", "UPDATE tenant_features SET enabled = :e WHERE tenant_id = :t AND feature = 'razorpay'", e=on, t=p.t["id"])
            await invalidate_feature_cache(p.t["id"])

    async def go(client):
        await asyncio.to_thread(_rules, p.schema, pay_online="off" if missing == "off" else "required")
        await switch(False)
        try:
            assert (await _ok(await client.get(_url(p.t, "booking"))))["pay_online"] == "off"
            me = await _setup(client, p)
            assert me.held["to_pay"] is None and (await me.post("payment")).status_code == 409
            assert (await _ok(await me.post("confirm")))["status"] == "scheduled"
            settings = await _ok(await client.get("/api/v1/settings/online-booking", headers=_bearer(await _staff_login(client, p.t["admin"]))))
            assert settings["payments_ready"] is (missing == "off")
        finally:
            await switch(True)
    _scenario(go)


# ── money that no bill takes ─────────────────────────────────────────────────

def test_a_cancelled_appointment_is_returned_by_billing(p):
    async def go(client):
        me = await _setup(client, p)
        _, payment, _ = await _pay(client, p, me)
        desk, billing = _bearer(await _staff_login(client, p.t["desk"])), _bearer(await _staff_login(client, p.t["billing"]))
        listed = lambda: client.get("/api/v1/billing/online-payments", headers=billing)     # noqa: E731
        [shown] = [a for a in await _ok(await client.get("/api/v1/appointments", headers=desk, params={"patient_id": str(me.patient)}))]
        assert shown["paid_online"] == "500.00"
        await _ok(await me.post("cancel"))
        await _work(p)
        seen = await _mine(client, p, me)
        assert (seen["status"], seen["to_return"], seen["returned"]) == ("cancelled", "500.00", False)
        assert p.rz.sent == []                                                                  # "manual": billing decides
        [entry] = [r for r in await _ok(await listed()) if r["patient_id"] == str(me.patient)]
        assert (entry["to_return"], entry["no_show"], entry["reason"]) == ("500.00", False, "the appointment was cancelled")
        for who in (desk, me.auth):
            assert (await client.post(f"/api/v1/billing/online-payments/{entry['id']}/return", headers=who)).status_code in (401, 403)

        p.rz.refuse = "insufficient balance"
        assert (await client.post(f"/api/v1/billing/online-payments/{entry['id']}/return", headers=billing)).status_code == 204
        await _work(p)
        [again] = [r for r in await _ok(await listed()) if r["id"] == entry["id"]]
        assert again["failure"] == "Razorpay: insufficient balance"
        p.rz.refuse = None
        assert (await client.post(f"/api/v1/billing/online-payments/{entry['id']}/return", headers=billing)).status_code == 204
        assert (await client.post(f"/api/v1/billing/online-payments/{entry['id']}/return", headers=billing)).status_code == 409   # once
        await _work(p)
        [sent] = p.rz.sent
        assert (sent["payment_id"], sent["amount_paise"]) == (payment["id"], 50000)
        assert (await _mine(client, p, me))["returned"] is True
        assert all(r["id"] != entry["id"] for r in await _ok(await listed()))

        row = await _row(p, me)                                                                 # the bank sends it back days later
        await _ok(await _tell(client, p, "refund.failed", refund={"id": row["gateway_refund_id"], "payment_id": payment["id"]}))
        [failed] = [r for r in await _ok(await listed()) if r["id"] == entry["id"]]
        assert failed["failure"] == "Razorpay could not return the money"
        by_hand = f"/api/v1/billing/online-payments/{entry['id']}/returned-by-hand"
        assert (await client.post(by_hand, headers=billing, json={"note": ""})).status_code == 422
        assert (await client.post(by_hand, headers=billing, json={"note": "Bank transfer 12"})).status_code == 204
        assert (await _row(p, me))["status"] == "returned"
        actions = await _fetch(p.schema, "SELECT action FROM audit_logs WHERE resource_type = 'appointment_prepayment' AND resource_id = :i"
                                         " ORDER BY timestamp", i=entry["id"])
        assert [a["action"] for a in actions] == ["PAID_ONLINE", "REFUND", "REFUND", "REFUND_BY_HAND"]
    _scenario(go)


def test_returned_by_itself_when_the_hospital_chose_so(p):
    async def go(client):
        await _exec(p.schema, "INSERT INTO hospital_settings (key, value) VALUES ('online_refunds', '\"automatic\"'::jsonb)")
        me = await _setup(client, p)
        await _pay(client, p, me)
        await _ok(await client.patch(f"/api/v1/appointments/{me.id}/cancel", json={"reason": "Doctor away"},
                                    headers=_bearer(await _staff_login(client, p.t["desk"]))))
        await _work(p)
        assert len(p.rz.sent) == 1 and (await _mine(client, p, me))["returned"] is True
    _scenario(go)


def test_paid_too_late_goes_back_and_the_time_stays_free(p):
    async def go(client):
        me = await _setup(client, p)
        order = await _ok(await me.post("payment"))
        await _exec(p.schema, "UPDATE appointments SET hold_expires_at = now() - interval '1 minute' WHERE id = :a", a=uuid.UUID(me.id))
        await _ok(await _tell(client, p, "payment.captured", payment=_payment(order["order_id"], 500)))
        row = await _row(p, me)
        assert (row["status"], row["return_reason"]) == ("to_return", "paid after the time was released")
        [appt] = await _fetch(p.schema, "SELECT status FROM appointments WHERE id = :a", a=uuid.UUID(me.id))
        assert appt["status"] == "held"                 # run out; the next booking or the worker frees it
    _scenario(go)


def test_a_lower_fee_at_check_in_returns_the_rest_and_a_higher_one_leaves_a_balance(p):
    async def go(client):
        for now_fee, used, back, balance in ((300, 300, 200, 0), (800, 500, 0, 300)):
            me = await _setup(client, p)
            await _pay(client, p, me)
            await _exec(p.schema, "UPDATE doctors SET consultation_fee = :f WHERE id = :d", f=now_fee, d=me.doctor)
            done = await _desk(client, p, me)
            [bill] = await _fetch(p.schema, "SELECT * FROM invoices WHERE visit_id = :v", v=uuid.UUID(done["visit_id"]))
            row = await _row(p, me)
            assert (row["used_amount"], row["amount"] - row["used_amount"], bill["total"] - bill["paid_amount"]) == (used, back, balance)
            assert row["status"] == ("to_return" if back else "used") and done["needs_payment"] is bool(balance)
    _scenario(go)


def test_a_missed_appointment_waits_for_billing(p):
    async def go(client):
        await _exec(p.schema, "INSERT INTO hospital_settings (key, value) VALUES ('online_refunds', '\"automatic\"'::jsonb)")
        me = await _setup(client, p)
        await _pay(client, p, me)
        await _exec(p.schema, "UPDATE appointments SET status = 'no_show' WHERE id = :a", a=uuid.UUID(me.id))
        await _work(p)
        assert p.rz.sent == []
        billing = _bearer(await _staff_login(client, p.t["billing"]))
        [entry] = [r for r in await _ok(await client.get("/api/v1/billing/online-payments", headers=billing)) if r["patient_id"] == str(me.patient)]
        assert entry["no_show"] is True
        assert (await client.post(f"/api/v1/billing/online-payments/{entry['id']}/return", headers=billing)).status_code == 204
        await _work(p)
        assert len(p.rz.sent) == 1
    _scenario(go)


# ── at the same moment ───────────────────────────────────────────────────────

def test_at_the_same_moment_it_counts_once(p):
    async def go(client):
        me = await _setup(client, p)
        orders = [await _ok(r) for r in await asyncio.gather(*(me.post("payment") for _ in range(4)))]
        assert len({o["order_id"] for o in orders}) == 1
        payment = _payment(orders[0]["order_id"], 500)
        p.rz.paid[orders[0]["order_id"]] = payment
        answers = await asyncio.gather(*(_tell(client, p, "payment.captured", payment=payment) for _ in range(3)), me.post("payment/check"))
        assert all(a.status_code == 200 for a in answers)
        assert sum(a.json() == {"status": "processed"} for a in answers) <= 1 and (await _row(p, me))["status"] == "paid"
        events = await _fetch(p.schema, "SELECT 1 FROM outbox_events WHERE aggregate_id = :a AND event_type = 'appointment.booked'", a=uuid.UUID(me.id))
        assert len(events) == 1

        late = await _setup(client, p, hour=11)          # booked without paying; the money comes while the desk checks in
        order = await _ok(await late.post("payment"))
        await _ok(await late.post("confirm"))
        desk = _bearer(await _staff_login(client, p.t["desk"]))
        paid, done = await asyncio.gather(_tell(client, p, "payment.captured", payment=_payment(order["order_id"], 500)),
                                          client.post(f"/api/v1/appointments/{late.id}/checkin", json={}, headers=desk))
        assert (paid.status_code, done.status_code) == (200, 200)
        [bill] = await _fetch(p.schema, "SELECT status, paid_amount FROM invoices WHERE visit_id = :v", v=uuid.UUID(done.json()["visit_id"]))
        assert (bill["status"], bill["paid_amount"], (await _row(p, late))["status"]) == ("paid", D("500.00"), "used")
    _scenario(go)


# ── reports ──────────────────────────────────────────────────────────────────

def test_the_days_money_includes_it_before_and_after_check_in(p):
    async def go(client):
        admin = _bearer(await _staff_login(client, p.t["admin"]))
        today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().isoformat()

        async def totals():
            day = await _ok(await client.get("/api/v1/cash-shifts/reports/day-end", headers=admin, params={"date": today}))
            mis = await _ok(await client.get("/api/v1/reports/mis/collections", headers=admin, params={"start_date": today, "end_date": today}))
            account = next((a for a in day["accounts"] if a["account"] == "hospital"), {"collected_online": 0, "refunded_online": 0})
            return [D(str(x)) for x in (day["not_in_shift_total"], account["collected_online"], account["refunded_online"],
                                        mis["collected"]["total"], mis["refunded"]["total"])]
        start = await totals()
        me, gone = await _setup(client, p), await _setup(client, p, hour=11)
        await _pay(client, p, me)
        await _pay(client, p, gone)
        paid = await totals()
        assert [b - a for a, b in zip(start, paid)] == [1000, 1000, 0, 1000, 0]
        await _desk(client, p, me)
        assert await totals() == paid                                                           # it moved to a bill, it is not new money
        await _ok(await gone.post("cancel"))
        await _work(p)
        await prepayment_returned(client, gone)
        assert [b - a for a, b in zip(paid, await totals())] == [0, 0, 500, 0, 500]

    async def prepayment_returned(client, me):
        billing = _bearer(await _staff_login(client, p.t["billing"]))
        row = await _row(p, me)
        assert (await client.post(f"/api/v1/billing/online-payments/{row['id']}/return", headers=billing)).status_code == 204
        await _work(p)
    _scenario(go)


# ── migration ────────────────────────────────────────────────────────────────

def test_migration_0149_keeps_money_that_was_paid(p):
    async def go(client):
        me = await _setup(client, p)
        await _pay(client, p, me)
    _scenario(go)
    with pytest.raises(Exception, match="downgrade would lose"):
        _alembic(p.schema, "downgrade", "0148")
    assert _run(_fetch(p.schema, "SELECT 1 FROM appointment_prepayments LIMIT 1"))
