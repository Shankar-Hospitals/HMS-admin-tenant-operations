"""HMS-R070: OPD lab tests are billed on a bill of their own and paid at the billing desk before the lab starts."""
import asyncio
import uuid
from decimal import Decimal as D

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1 import lab as lab_api
from app.api.v1.billing import create_invoice
from app.api.v1.lab import (
    bill_lab_order, decline_lab_order, lab_orders_to_bill, list_lab_orders, reject_lab_order, update_lab_order_status,
)
from app.api.v1.routing import list_route_steps
from app.api.v1.tariff import read_billing_rules, save_billing_rules
from app.core import dependencies
from app.main import app
from app.models.tenant.visit import Visit
from app.schemas.invoice import InvoiceCreate
from app.schemas.lab import LabDecline, LabReject
from app.schemas.tariff import BillingRules
from app.services import visit_test_wait
from app.services.lab_order_service import save_prescribed_lab_tests
from tests.test_billing_carryovers_a50 import _call, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _exec, _fetch, _run
from tests.test_token_desk_r011_r012 import _doc, _issue, _refused
from tests.test_walkins_a09 import _with_session


@pytest.fixture(autouse=True)
def _hospital(tenant, monkeypatch):  # noqa: F811
    async def nothing(*_a, **_k):
        return None
    monkeypatch.setattr(lab_api.ws_manager, "broadcast", nothing)
    monkeypatch.setattr(dependencies, "get_cached_features", nothing)       # no cache: PostgreSQL answers
    monkeypatch.setattr(dependencies, "set_cached_features", nothing)
    _billing(tenant, True)
    yield
    _run(_exec(tenant[0], "DELETE FROM hospital_settings WHERE key = 'lab_payment'"))


def _billing(t, enabled):
    _run(_exec("public", "INSERT INTO tenant_features (id, tenant_id, feature, enabled) VALUES (gen_random_uuid(), :t, 'billing', :e)"
                         " ON CONFLICT (tenant_id, feature) DO UPDATE SET enabled = :e", t=t[2], e=enabled))


def _order(t, visit, *prices, status="ordered"):
    import json
    order, tests = uuid.uuid4(), [{"test_id": str(uuid.uuid4()), "test_code": f"T{n}", "test_name": f"Test {n}",
                                   **({} if p is None else {"price": p})} for n, p in enumerate(prices)]
    _run(_exec(t[0], "INSERT INTO lab_orders (id, visit_id, facility_id, uhid, tests, status, ordered_at)"
                     " SELECT :o, id, facility_id, uhid, CAST(:t AS jsonb), :s, now() FROM visits WHERE id = :v",
               o=order, v=visit, t=json.dumps(tests), s=status))
    return order


def _visit(t, **kw):
    return _issue(t, _doc(t, 500), **kw).visit_id


def _args(t, role):
    return dict(current_user=_user(t, role), facility_id=t[1])


def _bill(t, order, role="receptionist"):
    return _call(t, lambda s: bill_lab_order(order, session=s, **_args(t, role)))


def _decline(t, order, reason="Will do it elsewhere"):
    return _call(t, lambda s: decline_lab_order(order, LabDecline(reason=reason), session=s, **_args(t, "receptionist")))


def _move(t, order, status):
    return _call(t, lambda s: update_lab_order_status(order, status, session=s, **_args(t, "lab_technician")))


def _desk(t, visit=None):
    return {i.id: i for i in _call(t, lambda s: lab_orders_to_bill(visit_id=visit, session=s, **_args(t, "billing_officer")))}


def _lab_list(t, visit, role="lab_technician"):
    return {o.id: o for o in _call(t, lambda s: list_lab_orders(
        status_filter=None, visit_id=visit, page_size=200, session=s, **_args(t, role)))}


def _money(t, invoice, amount=None):
    cashier = _user(t)
    _open(t, cashier)
    return _pay(t, invoice, cashier, amount=amount)


def _state(t, order):
    return _run(_fetch(t[0], "SELECT * FROM lab_orders WHERE id = :o", o=order))[0]


def test_the_lab_starts_only_after_the_tests_are_paid(tenant):  # noqa: F811
    visit = _visit(tenant)
    order = _order(tenant, visit, 200, 150)
    assert "billing desk" in _refused(lambda: _move(tenant, order, "sample_pending"), 402)
    desk = _desk(tenant)[order]
    assert (desk.tests, desk.amount, desk.holds_lab, desk.declined) == (["Test 0", "Test 1"], D("350.00"), True, False)
    assert _lab_list(tenant, visit)[order].payment == "waiting"

    billed = _bill(tenant, order)
    assert _bill(tenant, order).invoice_id == billed.invoice_id         # a second click: the same bill, one charge
    assert order not in _desk(tenant)
    bills = {r["source"]: r for r in _run(_fetch(tenant[0], "SELECT * FROM invoices WHERE visit_id = :v", v=visit))}
    assert {k: v["total"] for k, v in bills.items()} == {"visit": D("500.00"), "visit_lab": D("350.00")}
    _run(_exec(tenant[0], "UPDATE lab_orders SET status = 'sample_pending' WHERE id = :o", o=order))   # reception sent the patient over
    _refused(lambda: _move(tenant, order, "sample_collected"), 402)
    _money(tenant, billed.invoice_id, 100)
    _refused(lambda: _move(tenant, order, "sample_collected"), 402)     # paid in part
    _money(tenant, billed.invoice_id)
    done = _move(tenant, order, "sample_collected")                     # the consultation itself is still unpaid
    assert (done.status, done.payment) == ("sample_collected", "paid")


def test_tests_added_later_do_not_hold_back_the_paid_ones(tenant):  # noqa: F811
    visit = _visit(tenant)
    first, second = _order(tenant, visit, 200), _order(tenant, visit, 300)
    bill = _bill(tenant, first).invoice_id
    _money(tenant, bill)
    assert _bill(tenant, second).invoice_id == bill
    states = {k: v.payment for k, v in _lab_list(tenant, visit).items()}
    assert states == {first: "paid", second: "waiting"}
    _move(tenant, first, "sample_pending")
    _refused(lambda: _move(tenant, second, "sample_pending"), 402)


def test_free_tests_need_no_payment_but_are_billed(tenant):  # noqa: F811
    order = _order(tenant, _visit(tenant), 0)
    _refused(lambda: _move(tenant, order, "sample_pending"), 402)
    _bill(tenant, order)
    assert _move(tenant, order, "sample_pending").payment == "paid"


def test_a_new_sample_after_a_rejection_is_not_paid_again(tenant):  # noqa: F811
    visit = _visit(tenant)
    order = _order(tenant, visit, 200, status="sample_collected")       # started before the update, not billed
    _call(tenant, lambda s: reject_lab_order(order, LabReject(reason="Clotted"), session=s, **_args(tenant, "lab_technician")))
    _move(tenant, order, "sample_pending")
    assert _move(tenant, order, "sample_collected").payment is None
    assert _desk(tenant)[order].holds_lab is False                      # still to bill, but the lab goes on


def test_an_emergency_is_never_held_back(tenant):  # noqa: F811
    visit = _visit(tenant)
    order = _order(tenant, visit, 200)
    _run(_exec(tenant[0], "UPDATE queue_tokens SET priority = 'emergency' WHERE visit_id = :v", v=visit))
    _move(tenant, order, "sample_pending")
    assert _move(tenant, order, "sample_collected").status == "sample_collected"
    assert _desk(tenant)[order].holds_lab is False


def test_the_hospital_can_let_the_lab_start_first(tenant):  # noqa: F811
    order, other = _order(tenant, _visit(tenant), 200), _order(tenant, _visit(tenant), 200)
    admin = _user(tenant, "hospital_admin")
    assert _call(tenant, lambda s: read_billing_rules(session=s, _={})).lab_payment == "first"
    _call(tenant, lambda s: save_billing_rules(BillingRules(lab_payment="later"), session=s, current_user=admin))
    assert _move(tenant, order, "sample_pending").payment is None
    with pytest.raises(ValidationError):
        BillingRules(lab_payment="never")
    _run(_exec(tenant[0], "DELETE FROM hospital_settings WHERE key = 'lab_payment'"))
    _refused(lambda: _move(tenant, other, "sample_pending"), 402)
    _billing(tenant, False)                                             # no billing in the plan: no desk to pay at
    _move(tenant, other, "sample_pending")


def test_a_patient_who_declines_pays_nothing_and_may_change_their_mind(tenant):  # noqa: F811
    visit = _visit(tenant)
    order = _order(tenant, visit, 200)
    desk = _decline(tenant, order)
    assert (desk.declined, desk.decline_reason, desk.holds_lab) == (True, "Will do it elsewhere", False)
    assert _state(tenant, order)["status"] == "cancelled" and order not in _lab_list(tenant, visit)
    _refused(lambda: _decline(tenant, order), 409)
    _refused(lambda: _move(tenant, order, "sample_pending"), 400)
    [entry] = _run(_fetch(tenant[0], "SELECT * FROM audit_logs WHERE resource_id = :o AND action = 'CANCEL'", o=str(order)))
    assert entry["reason"] == "Will do it elsewhere"
    assert not _run(_fetch(tenant[0], "SELECT id FROM invoices WHERE visit_id = :v AND source = 'visit_lab'", v=visit))

    _bill(tenant, order)
    row = _state(tenant, order)
    assert (row["status"], row["cancelled_at"], row["cancel_reason"]) == ("ordered", None, None)
    assert "on a bill" in _refused(lambda: _decline(tenant, order), 409)
    started = _order(tenant, visit, 100, status="processing")
    assert "already started" in _refused(lambda: _decline(tenant, started), 409)


def test_a_declined_test_ends_the_wait_and_the_lab_step(tenant):  # noqa: F811
    from tests.test_department_routing_r006_r007 import _route, _state as step_state
    visit = _visit(tenant)
    order = _order(tenant, visit, 200)
    step = _route(tenant, visit, "LAB", order, status="AWAITING_PATIENT", ids=[str(order)])
    _run(_exec(tenant[0], "UPDATE visits SET status = 'IN_CONSULTATION', sent_for_test_at = now() WHERE id = :v", v=visit))

    async def back(s):
        return (await visit_test_wait.waits_for_visits(s, [await s.get(Visit, visit)]))[visit]["back"]
    assert _call(tenant, back) is False

    def routing():
        rows = _call(tenant, lambda s: list_route_steps(destination=None, status=None, tab="waiting", q=None, page_size=200, session=s,
                                                        **_args(tenant, "receptionist")))
        return {r.id: r.pay_first for r in rows}
    assert routing()[step] is True
    _decline(tenant, order)
    assert _call(tenant, back) is True and step_state(tenant, step) == "CANCELLED"


def test_the_doctor_cannot_change_what_is_on_the_bill(tenant):  # noqa: F811
    visit = _visit(tenant)
    order = _order(tenant, visit, 200)
    _bill(tenant, order)

    async def save(s):
        await save_prescribed_lab_tests(s, await s.get(Visit, visit), None, [])
        await s.commit()
    _call(tenant, save)
    assert len(_state(tenant, order)["tests"]) == 1                     # kept, although the form no longer has it
    loose = _order(tenant, visit, 50)
    _call(tenant, save)
    assert not _run(_fetch(tenant[0], "SELECT id FROM lab_orders WHERE id = :o", o=loose))


def test_a_test_on_the_doctors_order_is_not_charged_from_the_price_list_as_well(tenant):  # noqa: F811
    from tests.test_payment_accounts_r044 import _service
    visit, service, test = _visit(tenant), _service(tenant, "lab", 100), uuid.uuid4()
    _run(_exec(tenant[0], "INSERT INTO lab_test_master (id, code, name, is_active, price) VALUES (:i, :c, 'CBC', true, 100)",
               i=test, c=f"C{test.hex[:6]}"))
    _run(_exec(tenant[0], "UPDATE services SET lab_test_id = :t WHERE id = :s", t=test, s=service))
    order = _order(tenant, visit, 100)
    _run(_exec(tenant[0], "UPDATE lab_orders SET tests = jsonb_set(tests, '{0,test_id}', to_jsonb(CAST(:t AS text))) WHERE id = :o",
               t=str(test), o=order))
    charge = lambda: _call(tenant, lambda s: create_invoice(InvoiceCreate(visit_id=visit, line_items=[{"service_id": service}]),  # noqa: E731
                                                            session=s, current_user=_user(tenant)))
    assert "Lab tests to bill" in _refused(charge, 409)
    _bill(tenant, order)
    assert charge().total == D("200.00")        # a second one on purpose


def test_orders_that_cannot_be_billed(tenant):  # noqa: F811
    visit = _visit(tenant)
    order = _order(tenant, visit, None)
    assert _desk(tenant)[order].amount is None
    assert "no server-snapshotted price" in _refused(lambda: _bill(tenant, order), 409)
    _refused(lambda: _bill(tenant, uuid.uuid4()), 404)
    elsewhere = dict(current_user=_user(tenant, "receptionist"), facility_id=uuid.uuid4())
    _refused(lambda: _call(tenant, lambda s: bill_lab_order(order, session=s, **elsewhere)), 404)
    priced = _order(tenant, visit, 100)
    _run(_exec(tenant[0], "UPDATE visits SET status = 'CANCELLED' WHERE id = :v", v=visit))
    _refused(lambda: _bill(tenant, priced), 409)
    assert priced not in _desk(tenant)


def test_two_desks_at_once_bill_the_tests_once(tenant):  # noqa: F811
    visit = _visit(tenant)
    orders = [_order(tenant, visit, 200), _order(tenant, visit, 300)]

    async def go():
        return await asyncio.gather(*(_with_session(tenant[0], lambda s, o=o: bill_lab_order(
            o, session=s, **_args(tenant, "receptionist"))) for o in orders * 2))
    assert len({b.invoice_id for b in _run(go())}) == 1
    [bill] = _run(_fetch(tenant[0], "SELECT total FROM invoices WHERE visit_id = :v AND source = 'visit_lab'", v=visit))
    assert bill["total"] == D("500.00")


def test_billing_and_declining_at_once_ends_one_way(tenant):  # noqa: F811
    for _ in range(4):
        visit = _visit(tenant)
        order = _order(tenant, visit, 200)

        async def go():
            return await asyncio.gather(
                _with_session(tenant[0], lambda s: bill_lab_order(order, session=s, **_args(tenant, "receptionist"))),
                _with_session(tenant[0], lambda s: decline_lab_order(order, LabDecline(reason="Too late"), session=s,
                                                                     **_args(tenant, "receptionist"))), return_exceptions=True)
        _, declined = _run(go())
        # Declined second: refused. Declined first: billing takes the order up again.
        assert not isinstance(declined, Exception) or (isinstance(declined, HTTPException) and declined.status_code == 409)
        assert _state(tenant, order)["status"] == "ordered"


@pytest.mark.parametrize("path", ["/to-bill", "/{order_id}/bill", "/{order_id}/decline"])
def test_only_the_desk(path):
    route = next(r for r in app.routes if getattr(r, "path", "") == f"/api/v1/lab{path}")
    [check] = [d.call for d in route.dependant.dependencies if d.name == "current_user"]
    for role in ("receptionist", "billing_officer", "hospital_admin"):
        _run(check(current_user={"sub": "x", "role": role}))
    for role in ("lab_technician", "doctor", "nurse", "pharmacist", "auditor"):
        with pytest.raises(HTTPException) as exc:
            _run(check(current_user={"sub": "x", "role": role}))
        assert exc.value.status_code == 403


def test_migration_0148_is_reversible(tenant):  # noqa: F811
    columns = lambda: {r["column_name"] for r in _run(_fetch(tenant[0], "SELECT column_name FROM information_schema.columns"  # noqa: E731
                       " WHERE table_schema = :s AND table_name = 'lab_orders' AND column_name LIKE 'cancel%'", s=tenant[0]))}
    order = _order(tenant, _visit(tenant), 200)
    _decline(tenant, order)
    assert columns() == {"cancelled_at", "cancelled_by", "cancel_reason"}
    _alembic(tenant[0], "downgrade", "0147")
    assert columns() == set() and _state(tenant, order)["status"] == "ordered"
    _alembic(tenant[0], "upgrade", "head")
    assert len(columns()) == 3
