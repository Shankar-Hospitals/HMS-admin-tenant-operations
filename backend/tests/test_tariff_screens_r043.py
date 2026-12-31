"""HMS-R043: the price list on screen. A price applies from its day, bills are priced by the server and carry the service
code, typed charges need a right, and a department may see patients only after payment."""
import asyncio
import uuid
from datetime import timedelta
from decimal import Decimal as D

import pytest
from fastapi import HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import tariff as api
from app.api.v1.billing import create_invoice, list_invoice_lines
from app.api.v1.consultations import create_consultation
from app.api.v1.departments import update_department
from app.api.v1.doctors import get_doctor, update_doctor
from app.api.v1.visits import list_visits, transition_visit_status
from app.core.invoice_pdf_service import _description, _line_snapshot
from app.models.tenant.doctor import Doctor
from app.schemas.consultation import ConsultationCreate
from app.schemas.department import DepartmentUpdate
from app.schemas.doctor import DoctorUpdate
from app.schemas.invoice import InvoiceCreate
from app.schemas.tariff import BillingRules, RatePlanCreate, ServiceCreate, ServicePriceChange, VisitRatePlan
from app.schemas.visit import VisitStatusUpdate
from app.services import tariff
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _columns, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_token_desk_r011_r012 import _bills, _dept, _doc, _issue, _refused, _set_visit


def _admin(t):
    return _user(t, "hospital_admin")


def _today(t):
    return _call(t, tariff.tenant_today)


def _new(t, price=None, gst="0", **kw):
    code = f"S{uuid.uuid4().hex[:7]}".upper()
    service = _call(t, lambda s: api.create_service(ServiceCreate(code=code, name=f"Dressing {code}", category="procedure",
                                                                  gst_rate=D(gst), sac_hsn="999312"),
                                                    session=s, current_user=_admin(t)))
    if price is not None:
        _set(t, service.id, price, _today(t), **kw)
    return service


def _set(t, service, price, day, **kw):
    return _call(t, lambda s: api.change_service_price(service, ServicePriceChange(price=D(str(price)), effective_from=day, **kw),
                                                       session=s, current_user=_admin(t)))


def _plan(t):
    code = f"P{uuid.uuid4().hex[:6]}"
    return _call(t, lambda s: api.create_rate_plan(RatePlanCreate(code=code, name=code, plan_type="corporate"), session=s,
                                                   current_user=_admin(t))).id


def _charge(t, visit, *lines, role="receptionist", **kw):
    return _call(t, lambda s: create_invoice(InvoiceCreate(visit_id=visit, line_items=list(lines), **kw), session=s,
                                             current_user=_user(t, role)))


def _lines(t, bill):
    return _call(t, lambda s: list_invoice_lines(bill, session=s, _={}))


def _on(t, service, day, plan=None):
    quote = _call(t, lambda s: tariff.resolve_price(s, service, rate_plan_id=plan, facility_id=None, on=day))
    return quote and quote.amount


def _visit(t, dept=None, fee=500):
    return _issue(t, _doc(t, fee, dept), dept=dept)


def test_the_migration_adds_the_rule_and_can_be_undone():
    schema = f"r043_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "0143")
        _run(_exec(schema, "INSERT INTO departments (id, name) VALUES (:i, 'Old')", i=uuid.uuid4()))
        _alembic(schema, "upgrade", "0144")
        assert _run(_fetch(schema, "SELECT payment_rule FROM departments")) == [{"payment_rule": "warn"}]
        _alembic(schema, "downgrade", "0143")
        assert "payment_rule" not in _run(_columns(schema, "departments"))
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))


# ── prices ────────────────────────────────────────────────────────────────────

def test_a_price_applies_from_its_day_and_made_bills_keep_theirs(tenant):  # noqa: F811
    today = _today(tenant)
    service = _new(tenant, 100)
    token = _visit(tenant)
    bill = _charge(tenant, token.visit_id, {"service_id": service.id})
    later = today + timedelta(days=5)
    _set(tenant, service.id, 130, later)
    assert [_on(tenant, service.id, d) for d in (today, later - timedelta(days=1), later)] == [D("100.00"), D("100.00"), D("130.00")]
    _set(tenant, service.id, 110, today + timedelta(days=2))        # before the planned one, which stays
    assert _on(tenant, service.id, later - timedelta(days=1)) == D("110.00") and _on(tenant, service.id, later) == D("130.00")
    _set(tenant, service.id, 105, today)                            # the same day again: corrected in place
    assert _on(tenant, service.id, today) == D("105.00")
    assert _lines(tenant, bill.id)[-1].rate == D("100.00")
    assert "today or later" in _refused(lambda: _set(tenant, service.id, 1, today - timedelta(days=1)), 422)


def test_two_changes_at_once_leave_one_price_per_day(tenant):  # noqa: F811
    today, service = _today(tenant), _new(tenant, 100)

    async def go():
        engine = _engine(tenant[0])
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def one(price):
            async with maker() as s:
                await api.change_service_price(service.id, ServicePriceChange(price=D(price), effective_from=today + timedelta(days=3)),
                                               session=s, current_user=_admin(tenant))
        try:
            await asyncio.gather(one("120"), one("140"))
        finally:
            await engine.dispose()

    _run(go())
    rows = _run(_fetch(tenant[0], "SELECT price FROM service_prices WHERE service_id = :s AND effective_to IS NULL", s=service.id))
    assert len(rows) == 1 and rows[0]["price"] in (D("120.00"), D("140.00"))


def test_editing_a_doctor_does_not_bring_an_old_fee_back(tenant):  # noqa: F811
    today, doctor = _today(tenant), _doc(tenant, 500)

    async def link(s):
        await tariff.sync_doctor_fee(s, await s.get(Doctor, doctor), on=today - timedelta(days=30))
        await s.commit()
    _call(tenant, link)
    [service] = _run(_fetch(tenant[0], "SELECT id FROM services WHERE doctor_id = :d", d=doctor))
    # A price planned earlier that starts today: only the price list knows it.
    _run(_exec(tenant[0], "UPDATE service_prices SET effective_to = :y WHERE service_id = :s", y=today - timedelta(days=1), s=service["id"]))
    _run(_exec(tenant[0], "INSERT INTO service_prices (id, service_id, rate_plan_id, price, effective_from)"
                          " SELECT :i, :s, id, 650, :t FROM rate_plans WHERE is_default", i=uuid.uuid4(), s=service["id"], t=today))
    _call(tenant, lambda s: update_doctor(doctor, DoctorUpdate(full_name="Renamed"), session=s, current_user=_admin(tenant)))
    assert _on(tenant, service["id"], today) == D("650.00")
    assert _call(tenant, lambda s: get_doctor(doctor, session=s, _=_admin(tenant))).consultation_fee == 650
    _call(tenant, lambda s: update_doctor(doctor, DoctorUpdate(consultation_fee=700), session=s, current_user=_admin(tenant)))
    assert _on(tenant, service["id"], today) == D("700.00")
    _set(tenant, service["id"], 720, today)     # and from the price list to the doctor's record
    assert _run(_fetch(tenant[0], "SELECT consultation_fee AS f FROM doctors WHERE id = :d", d=doctor)) == [{"f": D("720.00")}]


# ── charging ──────────────────────────────────────────────────────────────────

def test_the_server_prices_by_plan_and_adds_gst_and_the_code(tenant):  # noqa: F811
    today, plan = _today(tenant), _plan(tenant)
    service, general_only = _new(tenant, 200, gst="18"), _new(tenant, 50)
    _set(tenant, service.id, 150, today, rate_plan_id=plan)
    visit = _visit(tenant).visit_id
    listed = _call(tenant, lambda s: api.billing_catalogue(visit, q=service.code, limit=20, session=s, current_user=_user(tenant)))
    assert [(i.code, i.price) for i in listed.items] == [(service.code, D("200.00"))]
    _call(tenant, lambda s: api.set_visit_rate_plan(visit, VisitRatePlan(rate_plan_id=plan), session=s, current_user=_user(tenant)))
    listed = _call(tenant, lambda s: api.billing_catalogue(visit, q=service.code, limit=20, session=s, current_user=_user(tenant)))
    assert (listed.rate_plan_id, listed.items[0].price) == (plan, D("150.00"))

    bill = _charge(tenant, visit, {"service_id": service.id, "qty": 2, "description": "Something else"}, {"service_id": general_only.id})
    first, second = _lines(tenant, bill.id)[-2:]
    assert (first.rate, first.gst_rate, first.cgst, first.sgst, first.total) == (D("150.00"), D("18.00"), D("27.00"), D("27.00"), D("354.00"))
    assert second.rate == D("50.00")            # the plan has no price for it
    assert (first.description, first.details["service_code"]) == (service.name, service.code)
    assert bill.line_items[-1]["service_code"] == general_only.code
    assert service.code in _description(_line_snapshot(first))


def test_only_those_with_the_right_type_a_charge_or_another_price(tenant):  # noqa: F811
    visit, service, unpriced = _visit(tenant).visit_id, _new(tenant, 100), _new(tenant)
    typed, dearer = {"description": "Ambulance", "amount": 300}, {"service_id": service.id, "rate": 90}
    assert "price list" in _refused(lambda: _charge(tenant, visit, typed), 403)
    _refused(lambda: _charge(tenant, visit, dearer), 403)
    _charge(tenant, visit, {"service_id": service.id, "amount": 100})       # the listed price said again is fine
    _refused(lambda: _charge(tenant, visit, {"service_id": unpriced.id, "amount": 10}), 422)
    _refused(lambda: _charge(tenant, visit, {"service_id": unpriced.id}, role="billing_officer"), 422)
    _charge(tenant, visit, typed, dearer, {"service_id": unpriced.id, "amount": 10}, role="billing_officer")
    [audit] = _run(_fetch(tenant[0], "SELECT new_value FROM audit_logs WHERE resource_type = 'invoice' AND visit_id = :v"
                                     " AND new_value::text LIKE '%other_than_list_price%'", v=visit))
    assert audit["new_value"]["other_than_list_price"] == [{"service": service.code, "list_price": "100.00", "charged": "90.00"}]
    try:
        _call(tenant, lambda s: api.save_billing_rules(BillingRules(typed_charges="counter"), session=s, current_user=_admin(tenant)))
        _charge(tenant, visit, typed)
    finally:
        _call(tenant, lambda s: api.save_billing_rules(BillingRules(typed_charges="billing"), session=s, current_user=_admin(tenant)))


def test_the_visits_doctor_comes_first_and_the_list_is_paged(tenant):  # noqa: F811
    token = _visit(tenant)

    async def link(s):
        for doctor in (await s.scalars(tariff.select(Doctor))).all():
            await tariff.sync_doctor_fee(s, doctor)
        await s.commit()
    _call(tenant, link)
    listed = _call(tenant, lambda s: api.billing_catalogue(token.visit_id, q="", limit=5, session=s, current_user=_user(tenant)))
    [mine] = _run(_fetch(tenant[0], "SELECT doctor_id FROM visits WHERE id = :v", v=token.visit_id))
    assert (listed.items[0].doctor_id, listed.items[0].price) == (mine["doctor_id"], D("500.00"))
    assert not _call(tenant, lambda s: api.billing_catalogue(token.visit_id, q="", limit=5, session=s,
                                                             current_user=_user(tenant, "receptionist"))).may_type_charges
    pages = [_call(tenant, lambda s, n=n: api.list_services(q="", category=None, include_inactive=False, limit=2, page=n, response=Response(),
                                                            session=s, _={})) for n in (1, 2)]
    ids = [row.id for page in pages for row in page]
    assert len(set(ids)) == 4 and all(row.price is not None for row in pages[0])


# ── payment before the doctor ─────────────────────────────────────────────────

def _rule(t, dept, rule):
    _call(t, lambda s: update_department(dept, DepartmentUpdate(payment_rule=rule), session=s, current_user=_admin(t)))


def _notice(t, token):
    rows = _call(t, lambda s: list_visits(patient_id=None, status_filter=None, department_id=None, open_only=False, page=1,
                                          page_size=200, response=Response(), session=s, current_user=_admin(t)))
    return next(r for r in rows if r.id == token.visit_id).payment_notice


def _call_in(t, token):
    return _call(t, lambda s: transition_visit_status(token.visit_id, VisitStatusUpdate(status="IN_CONSULTATION"), session=s,
                                                      current_user=_admin(t)))


def test_a_department_can_hold_unpaid_patients_back(tenant):  # noqa: F811
    dept = _dept(tenant)
    token = _visit(tenant, dept)
    _set_visit(tenant, token, "WAITING_FOR_DOCTOR")
    assert _notice(tenant, token) == "warn"
    _rule(tenant, dept, "off")
    assert _notice(tenant, token) is None
    _rule(tenant, dept, "block")
    assert _notice(tenant, token) == "block"
    assert "not paid" in _refused(lambda: _call_in(tenant, token), 402)
    # Starting the notes calls the patient in as well, so it is held back too.
    [user] = _run(_fetch(tenant[0], "SELECT d.user_id FROM visits v JOIN doctors d ON d.id = v.doctor_id WHERE v.id = :v", v=token.visit_id))
    doctor = {**_user(tenant, "doctor"), "sub": str(user["user_id"])}
    _refused(lambda: _call(tenant, lambda s: create_consultation(ConsultationCreate(visit_id=token.visit_id, notes="x"), session=s,
                                                                 current_user=doctor)), 402)
    cashier = _user(tenant)
    _open(tenant, cashier)
    _pay(tenant, _bills(tenant, token)[0]["id"], cashier)
    assert _notice(tenant, token) is None
    assert _call_in(tenant, token).status == "IN_CONSULTATION"


def test_a_warning_and_an_emergency_do_not_hold_the_patient_back(tenant):  # noqa: F811
    warned = _visit(tenant)
    _set_visit(tenant, warned, "WAITING_FOR_DOCTOR")
    assert _call_in(tenant, warned).status == "IN_CONSULTATION"
    dept = _dept(tenant)
    _rule(tenant, dept, "block")
    urgent = _visit(tenant, dept)
    _set_visit(tenant, urgent, "WAITING_FOR_DOCTOR")
    _run(_exec(tenant[0], "UPDATE queue_tokens SET priority = 'emergency' WHERE visit_id = :v", v=urgent.visit_id))
    assert _notice(tenant, urgent) == "warn"
    assert _call_in(tenant, urgent).status == "IN_CONSULTATION"



def test_the_new_price_routes_are_for_the_admin_and_the_plan_for_billing():
    allowed = {}
    for route in api.router.routes:
        for dep in route.dependant.dependencies:
            try:
                asyncio.run(dep.call({"sub": "x", "role": "receptionist", "tenant_schema": "t"})) if dep.name in ("current_user", "_") else None
            except HTTPException:
                allowed[route.path, *route.methods] = False
    refused = {path for path, *_ in allowed}
    assert {"/services/{service_id}/price-changes", "/billing-rules", "/visits/{visit_id}/rate-plan"} <= refused
    assert "/catalogue" not in refused
