"""
Paid OPD registration — regression tests for two bugs on main (found during A-13).

1. Walk-in registration (``POST /api/v1/queue``) for a doctor with a consultation fee crashed: it passed
   ``billing_started_at`` / ``billing_completed_at`` to ``Invoice``, which has no such columns (they are visit
   timestamps). Now the invoice is created and the visit carries the billing timestamps.
2. Razorpay keys moved from server settings to each hospital's integration (``RAZORPAY_*`` removed from
   ``Settings`` in e54c9da), but walk-in, check-in, billing and pharmacy still read ``settings.RAZORPAY_KEY_ID``
   (AttributeError → 500, after the registration had committed) and created orders without keys (always skipped).
   Now orders, POS payment requests and payment sync use the hospital's own keys; without a Razorpay connection
   the registration succeeds and the invoice stays open for payment at the counter.
"""
import uuid
from decimal import Decimal

import pytest

from app.api.v1 import appointments as appointments_api
from app.api.v1 import billing as billing_api
from app.api.v1 import queue as queue_api
from app.api.v1.appointments import checkin_appointment
from app.api.v1.queue import issue_token
from app.schemas.appointment import CheckInBody
from app.schemas.queue import QueueTokenCreate
from app.services import razorpay_keys
from app.services.razorpay_keys import RazorpayKeys, tenant_razorpay_keys
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _drop, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

D = Decimal
KEYS = RazorpayKeys(key_id="rzp_test_hospital", key_secret="hospital-secret")


@pytest.fixture(scope="module")
def tenant():
    schema = f"pay_{uuid.uuid4().hex[:8]}"
    tenant_id = _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema, tenant_id
    finally:
        _run(_exec(schema, "DELETE FROM public.tenant_provider_connections WHERE tenant_id = :t", t=tenant_id))
        _run(_drop(schema))


def _user(schema, role="receptionist"):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _one(schema, sql, **params):
    rows = _run(_fetch(schema, sql, **params))
    return rows[0] if rows else None


def _doctor(schema, fee):
    doctor_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr Pay', 'GM', :f)", d=doctor_id, u=uuid.uuid4(), f=fee))
    return doctor_id


def _patient(schema):
    patient_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Payer', 'male', '9000000077')",
               p=patient_id, u=f"PY-{uuid.uuid4().hex[:8]}"))
    return patient_id


def _appointment(schema, doctor_id):
    appt_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO appointments (id, patient_id, uhid, doctor_id, slot_time, status, type, channel,"
                       " appt_type, slot_kind, facility_id) VALUES (:a, :p, (SELECT uhid FROM patients WHERE id = :p),"
                       " :d, now(), 'scheduled', 'phone', 'phone', 'opd', 'slot',"
                       " (SELECT id FROM facilities WHERE is_default))",
               a=appt_id, p=_patient(schema), d=doctor_id))
    return appt_id


@pytest.fixture
def gateway(monkeypatch):
    """Records Razorpay order calls and broadcasts; ``state['keys']`` is what the hospital has configured."""
    state = {"keys": KEYS, "orders": [], "broadcasts": []}

    async def _keys(session, tenant_schema, account="hospital"):
        return state["keys"]

    def _create_order(**kwargs):
        state["orders"].append(kwargs)
        return {"id": f"order_{uuid.uuid4().hex[:10]}"}

    async def _broadcast(tenant, channel, payload):
        state["broadcasts"].append((channel, payload))

    async def _feature_ok(*args, **kwargs):
        return None

    for module in (queue_api, appointments_api, billing_api):
        monkeypatch.setattr(module, "tenant_razorpay_keys", _keys)
        monkeypatch.setattr(module.ws_manager, "broadcast", _broadcast)
    for module in (queue_api, appointments_api):
        monkeypatch.setattr(module, "create_razorpay_order", _create_order)
    monkeypatch.setattr(queue_api, "ensure_feature_enabled", _feature_ok)
    return state


def _pos(state):
    return [p for channel, p in state["broadcasts"] if channel == "pos:payment"]


def _walkin(schema, doctor_id, waive_fee=False, patient_id=None):
    payload = QueueTokenCreate(patient_id=patient_id or _patient(schema), doctor_id=doctor_id, queue_type="registration",
                               waive_fee=waive_fee, second_visit_reason="test")
    return _run(_with_session(schema, lambda s: issue_token(payload, session=s, current_user=_user(schema))))


def _check_in(schema, appt_id, waive_fee=False):
    facility_id = _one(schema, "SELECT id FROM facilities WHERE is_default")["id"]
    return _run(_with_session(schema, lambda s: checkin_appointment(
        appt_id, body=CheckInBody(waive_fee=waive_fee), session=s, current_user=_user(schema),
        facility_id=facility_id)))


# ── bug 1: paid walk-in ───────────────────────────────────────────────────────

def test_paid_walkin_creates_draft_invoice_and_stamps_visit_billing_start(tenant, gateway):
    schema, _ = tenant
    token = _walkin(schema, _doctor(schema, 500))
    invoice = _one(schema, "SELECT status, total, razorpay_order_id FROM invoices WHERE visit_id = :v", v=token.visit_id)
    assert invoice["status"] == "draft"
    assert D(str(invoice["total"])) == D("500.00")
    visit = _one(schema, "SELECT billing_started_at, billing_completed_at FROM visits WHERE id = :v", v=token.visit_id)
    assert visit["billing_started_at"] is not None and visit["billing_completed_at"] is None


def test_waived_followup_walkin_records_paid_zero_invoice(tenant, gateway):
    schema, _ = tenant
    doctor_id = _doctor(schema, 500)
    first = _walkin(schema, doctor_id)                               # A-17: a paid visit first, then the free revisit
    patient_id = _one(schema, "SELECT patient_id FROM visits WHERE id = :v", v=first.visit_id)["patient_id"]
    gateway["orders"].clear()
    gateway["broadcasts"].clear()
    token = _walkin(schema, doctor_id, waive_fee=True, patient_id=patient_id)
    invoice = _one(schema, "SELECT status, total, discount, payment_method FROM invoices WHERE visit_id = :v",
                   v=token.visit_id)
    assert (invoice["status"], invoice["payment_method"]) == ("paid", "follow_up")
    assert (D(str(invoice["total"])), D(str(invoice["discount"]))) == (D("0.00"), D("500.00"))
    visit = _one(schema, "SELECT billing_started_at, billing_completed_at FROM visits WHERE id = :v", v=token.visit_id)
    assert visit["billing_started_at"] is not None and visit["billing_completed_at"] is not None
    assert gateway["orders"] == [] and _pos(gateway) == []


# ── bug 2: hospital's own Razorpay keys ───────────────────────────────────────

def test_paid_walkin_creates_order_with_hospital_keys_and_sends_pos_request(tenant, gateway):
    schema, _ = tenant
    token = _walkin(schema, _doctor(schema, 300))
    assert len(gateway["orders"]) == 1
    order = gateway["orders"][0]
    assert (order["key_id"], order["key_secret"], order["amount_rupees"]) == (KEYS.key_id, KEYS.key_secret, 300.0)
    invoice = _one(schema, "SELECT id, razorpay_order_id FROM invoices WHERE visit_id = :v", v=token.visit_id)
    assert invoice["razorpay_order_id"].startswith("order_")
    [pos] = _pos(gateway)
    assert pos["razorpay_key_id"] == KEYS.key_id
    assert pos["razorpay_order_id"] == invoice["razorpay_order_id"]
    assert "hospital-secret" not in repr(pos)


def test_paid_walkin_without_razorpay_still_registers(tenant, gateway):
    schema, _ = tenant
    gateway["keys"] = None
    token = _walkin(schema, _doctor(schema, 300))
    assert token.visit_id is not None
    invoice = _one(schema, "SELECT status, razorpay_order_id FROM invoices WHERE visit_id = :v", v=token.visit_id)
    assert (invoice["status"], invoice["razorpay_order_id"]) == ("draft", None)
    assert gateway["orders"] == [] and _pos(gateway) == []


def test_paid_check_in_uses_hospital_keys(tenant, gateway):
    schema, _ = tenant
    result = _check_in(schema, _appointment(schema, _doctor(schema, 400)))
    [order] = gateway["orders"]
    assert (order["key_id"], order["key_secret"]) == (KEYS.key_id, KEYS.key_secret)
    [pos] = _pos(gateway)
    assert pos["razorpay_key_id"] == KEYS.key_id
    invoice = _one(schema, "SELECT razorpay_order_id FROM invoices WHERE visit_id = :v", v=result.visit_id)
    assert invoice["razorpay_order_id"] == pos["razorpay_order_id"]


def test_paid_check_in_without_razorpay_does_not_fail(tenant, gateway):
    schema, _ = tenant
    gateway["keys"] = None
    result = _check_in(schema, _appointment(schema, _doctor(schema, 400)))
    assert result.visit_id is not None
    assert gateway["orders"] == [] and _pos(gateway) == []


def test_billing_public_config_returns_hospital_key_id(tenant, gateway):
    schema, _ = tenant
    out = _run(_with_session(schema, lambda s: billing_api.public_billing_config(session=s, current_user=_user(schema))))
    assert out == {"razorpay_key_id": KEYS.key_id}
    gateway["keys"] = None
    out = _run(_with_session(schema, lambda s: billing_api.public_billing_config(session=s, current_user=_user(schema))))
    assert out == {"razorpay_key_id": ""}


def test_no_code_reads_removed_razorpay_settings():
    from pathlib import Path
    app_dir = Path(__file__).resolve().parents[1] / "app"
    offenders = [str(p.relative_to(app_dir)) for p in app_dir.rglob("*.py")
                 if "settings.RAZORPAY_" in p.read_text(encoding="utf-8")]
    assert offenders == []


# ── key lookup ────────────────────────────────────────────────────────────────

def _connection(tenant_id, environment, status):
    return {"i": uuid.uuid4(), "t": tenant_id, "env": environment, "st": status, "ep": uuid.uuid4().hex}


def test_tenant_keys_prefer_enabled_live_connection(tenant, monkeypatch):
    schema, tenant_id = tenant
    asked = []

    async def _credentials(*, session, tenant_id, environment, provider="razorpay"):
        asked.append(environment)
        return f"rzp_{environment.lower()}", {"key_secret": "s3cret", "webhook_secret": "w"}, None
    monkeypatch.setattr(razorpay_keys, "get_razorpay_credentials", _credentials)

    def keys():
        return _run(_with_session(schema, lambda s: tenant_razorpay_keys(s, schema)))

    assert keys() is None  # no connection at all
    insert = ("INSERT INTO public.tenant_provider_connections (id, tenant_id, provider, capability, environment,"
              " status, credential_version, public_configuration, endpoint_id, created_at, updated_at)"
              " VALUES (:i, :t, 'razorpay', 'payment', :env, :st, 1, '{}'::jsonb, :ep, now(), now())")
    _run(_exec(schema, insert, **_connection(tenant_id, "TEST", "LIVE")))
    _run(_exec(schema, insert, **_connection(tenant_id, "LIVE", "DISABLED")))
    assert keys() == RazorpayKeys("rzp_test", "s3cret")  # the disabled LIVE connection is ignored
    _run(_exec(schema, "UPDATE public.tenant_provider_connections SET status = 'LIVE'"
                       " WHERE tenant_id = :t AND environment = 'LIVE'", t=tenant_id))
    assert keys() == RazorpayKeys("rzp_live", "s3cret")
    assert "s3cret" not in repr(keys())
    assert _run(_with_session(schema, lambda s: tenant_razorpay_keys(s, None))) is None
    assert asked == ["TEST", "LIVE", "LIVE"]
