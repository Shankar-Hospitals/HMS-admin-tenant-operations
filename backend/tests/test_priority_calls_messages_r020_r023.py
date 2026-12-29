"""HMS-R020: every priority offered at the desk is honoured on every list, in one order.
HMS-R021: visit timing and creating a visit answer; HMS-R022: store managers read medicines, and still cannot approve.
HMS-R023: the admin is told what happened to a staff message, and sees the patient messages that failed."""
import inspect
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from app.api.v1 import doctors as doctors_api
from app.api.v1 import users as users_api
from app.api.v1.notifications import failed_messages, message_summary
from app.api.v1.queue import list_queue
from app.api.v1.visits import create_visit, get_visit_tat, list_visits
from app.core import sms
from app.core.dependencies import get_current_user
from app.db.engine import get_session
from app.main import app
from app.schemas.doctor import DoctorOnboard
from app.schemas.doctor_reset import DoctorPasswordResetRequest
from app.schemas.queue import QueueTokenCreate
from app.schemas.visit import VisitCreate
from app.services.notification_delivery import CONSENT_SKIPPED
from app.services.queue_sla import PRIORITY_ORDER
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _exec, _fetch, _run
from tests.test_operations_manager_role import _roles
from tests.test_token_desk_r011_r012 import _dept, _doc, _issue
from tests.test_walkins_a09 import _patient

AGREED = ["emergency", "urgent", "pregnant", "disabled", "senior_citizen", "normal"]


def _defaults(fn) -> dict:
    """The plain defaults of an endpoint's Query parameters, for a direct call."""
    values = {}
    for name, p in inspect.signature(fn).parameters.items():
        if hasattr(p.default, "default") and not hasattr(p.default, "dependency"):
            values[name] = p.default.default
    return values


# ── R020 ──────────────────────────────────────────────────────────────────────

def test_the_agreed_order_covers_every_priority_the_desk_offers():
    offered = QueueTokenCreate.model_fields["priority"].annotation.__args__
    assert sorted(PRIORITY_ORDER, key=PRIORITY_ORDER.get) == AGREED and set(offered) == set(AGREED)


@pytest.mark.parametrize("stage, role", (("WAITING_FOR_NURSE", "nurse"), ("WAITING_FOR_DOCTOR", "doctor"), (None, "receptionist")))
def test_mixed_priorities_are_listed_in_the_agreed_order(tenant, stage, role):  # noqa: F811
    dept = _dept(tenant)
    doctor = _doc(tenant, dept=dept)
    # taken in the reverse of the agreed order, plus a second one of each: within one priority the token number decides
    taken = [_issue(tenant, doctor, dept=dept, priority=p) for p in [*reversed(AGREED), *AGREED]]
    user = _user(tenant, role)
    if role == "nurse":
        _run(_exec(tenant[0], "INSERT INTO nurse_departments (id, user_id, department_id, assigned_by) VALUES (:i, :u, :d, :u)",
                   i=uuid.uuid4(), u=uuid.UUID(user["sub"]), d=dept))
    if role == "doctor":
        _run(_exec(tenant[0], "UPDATE doctors SET user_id = :u WHERE id = :d", u=uuid.UUID(user["sub"]), d=doctor))
        _run(_exec(tenant[0], "UPDATE visits SET status = :s WHERE doctor_id = :d", s=stage, d=doctor))
    if stage:
        args = {**_defaults(list_visits), "status_filter": stage, "department_id": dept}
        rows = _call(tenant, lambda s: list_visits(**args, session=s, current_user=user))
    else:
        args = {**_defaults(list_queue), "department_id": dept}
        rows = _call(tenant, lambda s: list_queue(**args, session=s, _=user))
    number = {t.token_no: i for i, t in enumerate(taken)}
    assert [r.priority for r in rows] == [p for p in AGREED for _ in range(2)]
    assert all(number[a.token_no] < number[b.token_no] for a, b in zip(rows[::2], rows[1::2]))


# ── R021 ──────────────────────────────────────────────────────────────────────

def test_visit_timing_answers_also_for_a_billed_visit(tenant):  # noqa: F811
    cashier = _user(tenant)
    _open(tenant, cashier)
    token = _issue(tenant, _doc(tenant))
    [bill] = _run(_fetch(tenant[0], "SELECT id FROM invoices WHERE visit_id = :v", v=token.visit_id))
    _pay(tenant, bill["id"], cashier)
    timing = _call(tenant, lambda s: get_visit_tat(token.visit_id, session=s, _=cashier))
    assert timing["registered_at"] and timing["registration_to_nurse_queue_seconds"] is not None


def test_creating_a_visit_answers_and_carries_the_patient_number(tenant):  # noqa: F811
    patient, doctor = _patient(tenant[0]), _doc(tenant)
    user = _user(tenant, "receptionist")

    def create(pid):
        return _call(tenant, lambda s: create_visit(VisitCreate(patient_id=pid, doctor_id=doctor), session=s,
                                                    current_user=user, facility_id=tenant[1]))
    visit = create(patient)
    [row] = _run(_fetch(tenant[0], "SELECT v.uhid = p.uhid AS same, v.status FROM visits v JOIN patients p ON p.id = v.patient_id"
                                   " WHERE v.id = :v", v=visit.id))
    assert (row["same"], row["status"]) == (True, "REGISTERED")
    with pytest.raises(HTTPException) as err:
        create(uuid.uuid4())
    assert err.value.status_code == 404


# ── R022 ──────────────────────────────────────────────────────────────────────

def _allowed(method, path):
    [route] = [r for r in app.routes if isinstance(r, APIRoute) and r.path == path and method in r.methods]
    return _roles(route.dependant)


def _get(tenant, role, path):  # noqa: F811
    """A real request, with every guard of the route, as ``role``."""
    async def ask(session):
        async def _session():
            yield session
        app.dependency_overrides[get_session] = _session
        app.dependency_overrides[get_current_user] = lambda: _user(tenant, role)
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
                return await client.get(f"/api/v1{path}")
        finally:
            app.dependency_overrides.clear()
    return _call(tenant, ask)


def test_a_store_manager_can_read_medicines_and_no_other_master_list(tenant):  # noqa: F811
    form, generic = uuid.uuid4(), uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO dosage_forms (id, code, name, calculation_type, is_active) VALUES (:i, 'TAB9', 'Tab9', 'UNIT', true)", i=form))
    _run(_exec(tenant[0], "INSERT INTO generic_medicines (id, code, name, is_active) VALUES (:i, 'GEN9', 'Gen9', true)", i=generic))
    _run(_exec(tenant[0], "INSERT INTO medicine_products (id, code, generic_medicine_id, brand_name, dosage_form_id, is_active)"
                          " VALUES (:i, 'PROD9', :g, 'Brand9', :f, true)", i=uuid.uuid4(), g=generic, f=form))
    answer = _get(tenant, "store_manager", "/master-data/medicine-products?q=brand9")
    assert (answer.status_code, [m["code"] for m in answer.json()]) == (200, ["PROD9"])
    assert _get(tenant, "receptionist", "/master-data/medicine-products").status_code == 403
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api/v1/master-data/") and "/medicine-products" not in route.path:
            assert _roles(route.dependant) - {"PHARMACY_MASTER_VIEW"}, route.path     # another check stands behind the permission
            assert "store_manager" not in _roles(route.dependant), route.path


def test_a_store_manager_still_cannot_approve_or_change_medicines(tenant):  # noqa: F811
    held = {r["code"] for r in _run(_fetch(tenant[0], "SELECT p.code FROM public.permissions p JOIN public.role_permissions r"
                                                      " ON r.permission_id = p.id WHERE r.role = 'store_manager'"))}
    assert {"PHARMACY_PO_CREATE", "PHARMACY_PO_SUBMIT", "PHARMACY_SUPPLIER_VIEW"} <= held
    assert not held & {"PHARMACY_PO_APPROVE", "PHARMACY_MASTER_CREATE", "PHARMACY_MASTER_EDIT"}


# ── R023: staff messages ──────────────────────────────────────────────────────

def _twilio(monkeypatch, state):
    """No service, one that accepts, or one that fails."""
    values = dict(TWILIO_ACCOUNT_SID="AC1", TWILIO_AUTH_TOKEN="t", TWILIO_SMS_FROM_NUMBER="+1000", TWILIO_WHATSAPP_FROM="")
    if state == "not_configured":
        values = dict.fromkeys(values, "")
    monkeypatch.setattr(sms, "settings", SimpleNamespace(**values))
    sent = []

    class Client:
        def __init__(self, *_):
            self.messages = self

        def create(self, **kw):
            if state == "failed":
                raise RuntimeError(f"rejected {kw['to']}")
            sent.append(kw["body"])

    import twilio.rest
    monkeypatch.setattr(twilio.rest, "Client", Client)
    return sent


@pytest.fixture
def _clean_users(tenant):  # noqa: F811
    yield
    _run(_exec(tenant[0], "DELETE FROM public.users WHERE tenant_id = :t", t=tenant[2]))


@pytest.mark.usefixtures("_clean_users")
@pytest.mark.parametrize("state", ("sent", "failed", "not_configured"))
def test_a_new_account_and_a_reset_report_what_happened_to_the_message(tenant, monkeypatch, caplog, state):  # noqa: F811
    sent = _twilio(monkeypatch, state)
    admin = _user(tenant, "hospital_admin")
    with caplog.at_level(logging.DEBUG):
        made = _call(tenant, lambda s: users_api.create_user(
            users_api.UserCreate(phone="+919000000123", full_name="Staff Person", role="nurse", send_via="sms"),
            session=s, current_user=admin))
        again = _call(tenant, lambda s: users_api.reset_user_password(
            uuid.UUID(made["id"]), users_api.PasswordResetRequest(send_via="whatsapp"), session=s, current_user=admin))
    assert (made["delivery_status"], again["delivery_status"]) == (state, state)
    first, second = made["temp_password"], again["temporary_password"]
    assert first and second and first != second
    assert [first in sent[0], second in sent[1]] == [True, True] if state == "sent" else sent == []
    assert first not in caplog.text and second not in caplog.text and "9000000123" not in caplog.text
    [row] = _run(_fetch(tenant[0], "SELECT hashed_password, must_change_password FROM public.users WHERE id = :i", i=uuid.UUID(made["id"])))
    assert row["must_change_password"] is True
    from app.core.security import verify_password
    assert verify_password(second, row["hashed_password"]) and not verify_password(first, row["hashed_password"])
    audit = _run(_fetch(tenant[0], "SELECT CAST(new_value AS TEXT) AS v FROM audit_logs WHERE resource_type = 'user'"))
    assert audit and not any(first in (a["v"] or "") or second in (a["v"] or "") for a in audit)


@pytest.mark.usefixtures("_clean_users")
def test_showing_the_password_once_sends_nothing_and_needs_no_phone(tenant, monkeypatch):  # noqa: F811
    sent = _twilio(monkeypatch, "sent")
    admin = _user(tenant, "hospital_admin")
    made = _call(tenant, lambda s: users_api.create_user(
        users_api.UserCreate(phone="+919000000124", full_name="Staff Two", role="nurse", send_via="none"),
        session=s, current_user=admin))
    assert (made["delivery_status"], sent) == ("not_requested", [])
    _run(_exec(tenant[0], "UPDATE public.users SET phone = NULL WHERE id = :i", i=uuid.UUID(made["id"])))
    for via, expected in (("none", "not_requested"), ("sms", "no_phone")):
        again = _call(tenant, lambda s: users_api.reset_user_password(
            uuid.UUID(made["id"]), users_api.PasswordResetRequest(send_via=via), session=s, current_user=admin))
        assert again["delivery_status"] == expected and again["temporary_password"]
    assert sent == []


@pytest.mark.usefixtures("_clean_users")
@pytest.mark.parametrize("state", ("sent", "failed", "not_configured"))
def test_a_doctor_account_reports_the_same(tenant, monkeypatch, state):  # noqa: F811
    _twilio(monkeypatch, state)

    async def _allow(*_):
        return True
    monkeypatch.setattr(doctors_api, "allow_tenant_admin_password_reset", _allow)
    admin = _user(tenant, "hospital_admin")
    made = _call(tenant, lambda s: doctors_api.onboard_doctor(DoctorOnboard(
        email=f"d{uuid.uuid4().hex[:8]}@example.com", phone="+919000000125", full_name="Doc Person", specialization="GM",
        schedule_later=True, send_via="sms"), session=s, current_user=admin))
    assert made.delivery_status == state and made.temp_password
    reset = _call(tenant, lambda s: doctors_api.reset_doctor_password(
        made.id, DoctorPasswordResetRequest(reason="forgot it", send_via="sms"), session=s, current_user=admin))
    assert reset.delivery_status == state and reset.temporary_password


# ── R023: patient messages ────────────────────────────────────────────────────

def _message(tenant, patient, status, error=None, age=timedelta(0), key="appt_confirmed"):  # noqa: F811
    at = datetime.now(timezone.utc) - age
    _run(_exec(tenant[0], "INSERT INTO notifications (id, patient_id, template_key, channels, status, variables, error, created_at)"
                          " VALUES (:i, :p, :k, '[\"whatsapp\", \"sms\"]', :s, '{}', :e, :a)",
               i=uuid.uuid4(), p=patient, k=key, s=status, e=error, a=at))


def test_failed_patient_messages_are_counted_by_day_and_listed_with_the_reason(tenant):  # noqa: F811
    _run(_exec(tenant[0], "DELETE FROM notifications"))
    patient = _patient(tenant[0])
    reason = "WhatsApp: channel is not configured for this hospital; SMS: channel is not configured for this hospital"
    for status in ("sent", "delivered", "read", "queued"):
        _message(tenant, patient, status)
    for _ in range(3):
        _message(tenant, patient, "failed", reason)
    _message(tenant, patient, "failed", CONSENT_SKIPPED)
    _message(tenant, patient, "failed", None, age=timedelta(days=2), key="old_key")
    _message(tenant, patient, "queued", age=timedelta(days=1))
    _message(tenant, patient, "failed", reason, age=timedelta(days=40))
    admin = _user(tenant, "hospital_admin")
    summary = _call(tenant, lambda s: message_summary(days=7, session=s, _=admin))
    counts = [(d.sent, d.failed, d.waiting, d.no_consent) for d in summary.days]
    assert counts == [(3, 3, 1, 1), (0, 0, 1, 0), (0, 1, 0, 0), *[(0, 0, 0, 0)] * 4]
    assert summary.stuck == 1
    assert [a.day - b.day for a, b in zip(summary.days, summary.days[1:])] == [timedelta(days=1)] * 6

    def failed(**kw):
        response = Response()
        args = {"page": 1, "page_size": 50, **kw}
        rows = _call(tenant, lambda s: failed_messages(**args, response=response, session=s, _=admin))
        return rows, response.headers["X-Total-Count"]
    rows, total = failed(page_size=2)
    assert (len(rows), total) == (2, "3")
    assert (rows[0].reason, rows[0].message, rows[0].patient_name) == (reason, "Appointment booked or hold confirmed", "Test Walkin")
    older, _ = failed(date_from=summary.days[2].day, date_to=summary.days[2].day)
    assert [r.message for r in older] == ["old_key"]


def test_only_the_hospital_admin_sees_the_message_pages():
    for path in ("summary", "failed"):
        assert _allowed("GET", f"/api/v1/notifications/{path}") == {"hospital_admin"}
