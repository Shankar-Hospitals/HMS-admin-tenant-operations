"""A-31 (HMS-R053): a check-up package is sold as one item at one price, and every part of it is followed."""
import json
import uuid
from datetime import timedelta
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.api.v1 import lab as lab_api
from app.api.v1 import tariff as api
from app.api.v1.billing import cancel_invoice, create_credit_note
from app.api.v1.patient_packages import extend_package, patient_packages
from app.api.v1.procedure_orders import mark_procedure_done
from app.core import dependencies
from app.schemas.invoice import CreditNoteCreate, RefundCreate
from app.schemas.procedure_order import ProcedureDone
from app.schemas.queue import QueueTokenCreate
from app.schemas.tariff import PackageDefinitionIn, PackageExtend, ServiceCreate, ServicePriceChange
from app.services import prepayments, tariff
from app.services.lab_billing_service import create_lab_invoice_if_needed
from app.services.lab_order_service import save_prescribed_lab_tests
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _columns, _drop, _exec, _fetch, _register, _run
from tests.test_lab_payment_r070 import _billing, _desk, _lab_list, _move, _order
from tests.test_tariff_screens_r043 import _charge, _lines, _new, _today
from tests.test_token_desk_r011_r012 import _cancel, _dept, _doc, _edit, _issue, _refused, _set_visit, _together
from tests.test_walkins_a09 import _patient


@pytest.fixture(autouse=True)
def _hospital(tenant, monkeypatch):  # noqa: F811
    async def nothing(*_a, **_k):
        return None
    monkeypatch.setattr(lab_api.ws_manager, "broadcast", nothing)
    monkeypatch.setattr(dependencies, "get_cached_features", nothing)
    monkeypatch.setattr(dependencies, "set_cached_features", nothing)
    _billing(tenant, True)


def _test(t, price=200):
    test, code = uuid.uuid4(), f"T{uuid.uuid4().hex[:6]}".upper()
    _run(_exec(t[0], "INSERT INTO lab_test_master (id, code, name, price, is_active) VALUES (:i, :c, :n, :p, true)",
               i=test, c=code, n=f"Test {code}", p=price))

    async def link(s):
        from app.models.tenant.lab_test_master import LabTestMaster
        await tariff.sync_lab_test_price(s, await s.get(LabTestMaster, test))
        await s.commit()
        return (await tariff._linked_service(s, lab_test_id=test)).id
    return test, _call(t, link)


def _doctor(t, fee=500, dept=None, **kw):
    """A doctor with the price-list entry that saving one on screen makes."""
    doctor = _doc(t, fee, dept, **kw)

    async def link(s):
        from app.models.tenant.doctor import Doctor
        await tariff.sync_doctor_fee(s, await s.get(Doctor, doctor))
        await s.commit()
        return (await tariff._linked_service(s, doctor_id=doctor)).id
    return doctor, _call(t, link)


def _define(t, package, *parts, days=30, role="hospital_admin"):
    return _call(t, lambda s: api.save_package(package, PackageDefinitionIn(valid_days=days, parts=list(parts)), session=s,
                                               current_user=_user(t, role)))


def _package(t, *parts, price=1500, days=30):
    today, code = _today(t), f"PK{uuid.uuid4().hex[:6]}".upper()
    package = _call(t, lambda s: api.create_service(ServiceCreate(code=code, name=f"Check-up {code}", category="package"), session=s,
                                                    current_user=_user(t, "hospital_admin")))
    _call(t, lambda s: api.change_service_price(package.id, ServicePriceChange(price=D(price), effective_from=today), session=s,
                                                current_user=_user(t, "hospital_admin")))
    _define(t, package.id, *parts, days=days)
    return package


def _sell(t, visit, package, **kw):
    return _charge(t, visit, {"service_id": package.id}, **kw)


def _cash(t, bill, amount=None):
    cashier = _user(t)
    _open(t, cashier)
    return _pay(t, bill, cashier, amount=amount)


def _sold(t, patient):
    return _call(t, lambda s: patient_packages(patient, session=s, _={}))


def _parts(t, patient):
    return {p["name"]: p["state"] for p in _sold(t, patient)[0]["parts"]}


def _order_of(t, visit):
    return _run(_fetch(t[0], "SELECT * FROM lab_orders WHERE visit_id = :v AND patient_package_id IS NOT NULL", v=visit))[0]


def _bill_of(t, token):
    return _run(_fetch(t[0], "SELECT * FROM invoices WHERE visit_id = :v AND source = 'visit'", v=token.visit_id))[0]


def _prescribe(t, visit, *tests):
    async def save(s):
        from types import SimpleNamespace as N
        from app.models.tenant.visit import Visit
        await save_prescribed_lab_tests(s, await s.get(Visit, visit), None, [N(test_id=i, notes=None) for i in tests])
        await s.commit()
    _call(t, save)


@pytest.fixture(scope="module")
def world(tenant):  # noqa: F811
    """One package: two tests, a dressing, the physician, and any doctor of a second department."""
    w = type("W", (), {})()
    w.physician, w.physician_service = _doctor(tenant, 500)
    w.eyes = _dept(tenant)
    w.eye_doctor, _ = _doctor(tenant, 700, w.eyes)
    (w.sugar, a), (w.lipids, b) = _test(tenant, 150), _test(tenant, 600)
    w.ecg = _new(tenant, 300)
    w.package = _package(tenant, {"service_id": a}, {"service_id": b}, {"service_id": w.ecg.id}, {"service_id": w.physician_service},
                         {"department_id": w.eyes})
    return w


def test_one_price_for_everything_and_nothing_starts_before_it_is_paid(tenant, world):  # noqa: F811
    patient = _patient(tenant[0])
    token = _issue(tenant, world.physician, patient)
    assert _bill_of(tenant, token)["total"] == D("500.00")
    bill = _sell(tenant, token.visit_id, world.package)
    assert bill.total == 1500                                   # the doctor's own fee is part of it now
    lines = {li.source: li for li in _lines(tenant, bill.id)}
    assert (lines["consultation"].total, lines["consultation"].discount) == (0, 500) and world.package.name in lines["consultation"].description
    order = _order_of(tenant, token.visit_id)
    assert {x["test_id"] for x in order["tests"]} == {str(world.sugar), str(world.lipids)}
    assert order["id"] not in _desk(tenant)                     # nothing more to bill
    _refused(lambda: _move(tenant, order["id"], "sample_pending"), 402)
    [procedure] = _run(_fetch(tenant[0], "SELECT * FROM procedure_orders WHERE visit_id = :v", v=token.visit_id))
    assert procedure["billing_status"] == "BILLED"

    def done():
        return _call(tenant, lambda s: mark_procedure_done(procedure["id"], ProcedureDone(), session=s, current_user=_user(tenant, "nurse")))
    _refused(done, 409)
    assert _sold(tenant, patient)[0]["state"] == "unpaid"

    _cash(tenant, bill.id)
    done()
    _move(tenant, order["id"], "sample_pending")
    assert _lab_list(tenant, token.visit_id)[order["id"]].payment == "paid"
    _run(_exec(tenant[0], "UPDATE lab_orders SET status = 'verified' WHERE id = :o", o=order["id"]))
    _set_visit(tenant, token, "CONSULTATION_COMPLETED")
    assert list(_parts(tenant, patient).values()) == ["done", "done", "done", "done", "open"]
    assert _sold(tenant, patient)[0]["state"] == "paid"


def test_results_add_no_lab_charge(tenant, world):  # noqa: F811
    token = _issue(tenant, world.physician)
    bill = _sell(tenant, token.visit_id, world.package)
    _cash(tenant, bill.id)
    order = _order_of(tenant, token.visit_id)
    found = _call(tenant, lambda s: create_lab_invoice_if_needed(s, order["id"], token.visit_id, order["tests"], None, _user(tenant)))
    assert found.id == bill.id
    assert len(_run(_fetch(tenant[0], "SELECT 1 FROM invoices WHERE visit_id = :v", v=token.visit_id))) == 1


def test_the_other_consultation_is_free_later_once_and_comes_back_when_cancelled(tenant, world):  # noqa: F811
    patient = _patient(tenant[0])
    token = _issue(tenant, world.physician, patient)
    sold = _sell(tenant, token.visit_id, world.package)
    early = _issue(tenant, world.eye_doctor, patient, world.eyes)
    assert _bill_of(tenant, early)["total"] == D("700.00")      # the package is not paid yet
    _cancel(tenant, early)
    _cash(tenant, sold.id)
    first = _issue(tenant, world.eye_doctor, patient, world.eyes)
    bill = _bill_of(tenant, first)
    assert (bill["total"], bill["status"], bill["payment_method"]) == (D("0.00"), "paid", "package")
    _cancel(tenant, first)
    again = _issue(tenant, world.eye_doctor, patient, world.eyes)
    assert _bill_of(tenant, again)["total"] == D("0.00")
    _set_visit(tenant, again, "CLOSED")
    assert _bill_of(tenant, _issue(tenant, world.eye_doctor, patient, world.eyes))["total"] == D("700.00")     # used


def test_two_check_ins_at_once_use_it_once(tenant, world):  # noqa: F811
    for _ in range(3):
        patient, other = _patient(tenant[0]), _doctor(tenant, 700, world.eyes)[0]
        token = _issue(tenant, world.physician, patient)
        _cash(tenant, _sell(tenant, token.visit_id, world.package).id)
        made = _run(_together(tenant[0], *(
            (lambda doctor: lambda s: _issue_in(s, tenant, patient, doctor, world.eyes))(d) for d in (world.eye_doctor, other))))
        assert not any(isinstance(m, Exception) for m in made), made
        assert sorted(_bill_of(tenant, m)["total"] for m in made) == [D("0.00"), D("700.00")]


async def _issue_in(s, t, patient, doctor, dept):
    from app.api.v1.queue import issue_token
    return await issue_token(QueueTokenCreate(patient_id=patient, doctor_id=doctor, department_id=dept, queue_type="consultation"),
                             session=s, current_user=_user(t, "receptionist"))


def test_an_expired_package_gives_nothing_until_billing_extends_it(tenant, world):  # noqa: F811
    patient = _patient(tenant[0])
    token = _issue(tenant, world.physician, patient)
    _cash(tenant, _sell(tenant, token.visit_id, world.package).id)
    today = _today(tenant)
    [sold] = _sold(tenant, patient)
    assert sold["valid_until"] == today + timedelta(days=30)
    _run(_exec(tenant[0], "UPDATE patient_packages SET valid_until = :d WHERE id = :p", d=today - timedelta(days=1), p=sold["id"]))
    assert _sold(tenant, patient)[0]["expired"] is True
    late = _issue(tenant, world.eye_doctor, patient, world.eyes)
    assert _bill_of(tenant, late)["total"] == D("700.00")
    _cancel(tenant, late)

    def extend(day):
        return _call(tenant, lambda s: extend_package(sold["id"], PackageExtend(valid_until=day, reason="Was travelling"), session=s,
                                                      current_user=_user(tenant)))
    _refused(lambda: extend(today - timedelta(days=1)), 422)
    assert extend(today)["expired"] is False
    assert _bill_of(tenant, _issue(tenant, world.eye_doctor, patient, world.eyes))["total"] == D("0.00")
    [log] = _run(_fetch(tenant[0], "SELECT * FROM audit_logs WHERE resource_id = :p AND action = 'UPDATE'", p=str(sold["id"])))
    assert log["reason"] == "Was travelling"


def test_the_free_follow_up_is_used_before_the_package(tenant):  # noqa: F811
    doctor, service = _doctor(tenant, 500, days=7, visits=1)
    other, _ = _doctor(tenant, 400)
    package, patient = _package(tenant, {"service_id": service}), _patient(tenant[0])
    _set_visit(tenant, _issue(tenant, doctor, patient), "CLOSED")
    token = _issue(tenant, other, patient)
    _cash(tenant, _sell(tenant, token.visit_id, package).id)
    assert _bill_of(tenant, _issue(tenant, doctor, patient))["payment_method"] == "follow_up"
    assert list(_parts(tenant, patient).values()) == ["open"]


def test_a_fee_already_paid_stays_and_the_part_waits(tenant, world):  # noqa: F811
    patient = _patient(tenant[0])
    token = _issue(tenant, world.physician, patient)
    _cash(tenant, _bill_of(tenant, token)["id"])
    bill = _sell(tenant, token.visit_id, world.package)
    assert bill.total == 2000 and _parts(tenant, patient)[f"Consultation — Doc {world.physician.hex[:4]}"] == "open"


def test_another_doctor_at_the_desk_takes_the_right_part(tenant, world):  # noqa: F811
    patient = _patient(tenant[0])
    first = _issue(tenant, world.physician, patient)
    _cash(tenant, _sell(tenant, first.visit_id, world.package).id)
    plain = _doctor(tenant, 300, world.eyes)[0]
    token = _issue(tenant, world.eye_doctor, patient, world.eyes)
    _edit(tenant, token, doctor_id=plain)                       # same department: still part of the package
    assert (_bill_of(tenant, token)["total"], _bill_of(tenant, token)["payment_method"]) == (D("0.00"), "package")
    dept = _dept(tenant)
    _edit(tenant, token, doctor_id=_doctor(tenant, 250, dept)[0], department_id=dept)
    assert (_bill_of(tenant, token)["total"], _bill_of(tenant, token)["status"]) == (D("250.00"), "pending")
    assert _parts(tenant, patient)[[n for n in _parts(tenant, patient) if n.startswith("Consultation, ")][0]] == "open"


def test_a_cancelled_or_credited_package_ends(tenant, world):  # noqa: F811
    patient = _patient(tenant[0])
    token = _issue(tenant, world.physician, patient)
    bill = _sell(tenant, token.visit_id, world.package)
    _call(tenant, lambda s: cancel_invoice(bill.id, RefundCreate(reason="Changed mind"), session=s, current_user=_user(tenant, "hospital_admin")))
    assert _sold(tenant, patient)[0]["state"] == "ended"
    order = _order_of(tenant, token.visit_id)
    assert _desk(tenant)[order["id"]].amount == D("750.00")     # ordinary tests again, to bill or to decline
    _prescribe(tenant, token.visit_id)                          # saving the doctor's form leaves them to the desk
    assert order["id"] in _desk(tenant)
    again = _sell(tenant, token.visit_id, world.package)        # and it can be sold again
    assert _desk(tenant, token.visit_id)[order["id"]].declined is True
    _cash(tenant, again.id)
    line = next(li for li in _lines(tenant, again.id) if li.source == "package")
    cashier = _user(tenant)
    _open(tenant, cashier, 5000)
    _call(tenant, lambda s: create_credit_note(again.id, CreditNoteCreate(reason="Patient left", lines=[{"invoice_line_id": line.id, "amount": line.total}]),
                                               session=s, current_user=cashier))
    assert _sold(tenant, patient)[0]["state"] == "ended"
    assert _bill_of(tenant, _issue(tenant, world.eye_doctor, patient, world.eyes))["total"] == D("700.00")


def test_a_test_the_doctor_ordered_is_not_paid_twice(tenant, world):  # noqa: F811
    token = _issue(tenant, world.physician)
    order = _order(tenant, token.visit_id, 150, 90)
    _run(_exec(tenant[0], "UPDATE lab_orders SET tests = jsonb_set(tests, '{0,test_id}', CAST(:t AS jsonb)) WHERE id = :o",
               t=json.dumps(str(world.sugar)), o=order))
    _sell(tenant, token.visit_id, world.package)
    assert _desk(tenant, token.visit_id)[order].amount == D("90.00")
    _prescribe(tenant, token.visit_id, world.lipids)            # the doctor's form lists a package test: it is there already
    left = _run(_fetch(tenant[0], "SELECT patient_package_id, tests FROM lab_orders WHERE visit_id = :v", v=token.visit_id))
    assert [len(r["tests"]) for r in left] == [2] and left[0]["patient_package_id"]


def test_it_is_sold_once_per_visit_and_one_at_a_time(tenant, world):  # noqa: F811
    token = _issue(tenant, world.physician)
    _refused(lambda: _charge(tenant, token.visit_id, {"service_id": world.package.id, "qty": 2}), 422)
    assert _sold(tenant, token.patient_id) == []                # nothing was kept
    _sell(tenant, token.visit_id, world.package)
    _refused(lambda: _sell(tenant, token.visit_id, world.package), 409)
    assert _bill_of(tenant, token)["total"] == D("1500.00")


def test_a_later_charge_does_not_stop_a_paid_package(tenant, world):  # noqa: F811
    token = _issue(tenant, world.physician)
    bill = _sell(tenant, token.visit_id, world.package)
    _cash(tenant, bill.id)
    _charge(tenant, token.visit_id, {"service_id": _new(tenant, 80).id})
    assert _sold(tenant, token.patient_id)[0]["state"] == "paid"
    _move(tenant, _order_of(tenant, token.visit_id)["id"], "sample_pending")


def test_a_change_of_parts_counts_for_new_sales(tenant):  # noqa: F811
    doctor = _doctor(tenant)[0]
    package = _package(tenant, {"service_id": _test(tenant)[1]})
    token = _issue(tenant, doctor)
    _sell(tenant, token.visit_id, package)
    _define(tenant, package.id, {"department_id": _dept(tenant)}, days=90)
    assert [p["kind"] for p in _sold(tenant, token.patient_id)[0]["parts"]] == ["lab"]
    later = _issue(tenant, doctor)
    _sell(tenant, later.visit_id, package)
    [sold] = _sold(tenant, later.patient_id)
    assert ([p["kind"] for p in sold["parts"]], sold["valid_until"]) == (["consultation"], _today(tenant) + timedelta(days=90))


def test_what_may_be_a_part(tenant, world):  # noqa: F811
    package = world.package.id
    good = _call(tenant, lambda s: api.read_package(package, session=s, _={}))["parts"]
    for part in ({"service_id": package}, {"service_id": uuid.uuid4()}, {"department_id": uuid.uuid4()}):
        _refused(lambda: _define(tenant, package, part), 422)
    same = {"service_id": world.ecg.id}
    _refused(lambda: _define(tenant, package, same, same), 422)
    _refused(lambda: _define(tenant, world.ecg.id, same), 404)
    for bad in ({}, {"service_id": package, "department_id": package}, {**same, "qty": 0}):
        with pytest.raises(ValidationError):
            PackageDefinitionIn(parts=[bad])
    assert _call(tenant, lambda s: api.read_package(package, session=s, _={}))["parts"] == good


def test_booking_online_does_not_ask_for_money_the_package_paid(tenant, world):  # noqa: F811
    patient = _patient(tenant[0])
    token = _issue(tenant, world.physician, patient)
    _cash(tenant, _sell(tenant, token.visit_id, world.package).id)

    async def to_pay(s, doctor):
        from datetime import datetime, timezone
        from types import SimpleNamespace as N
        return await prepayments.fee_to_pay(s, tenant[0], N(doctor_id=doctor, patient_id=patient, facility_id=None,
                                                            slot_time=datetime.now(timezone.utc)))
    assert _call(tenant, lambda s: to_pay(s, world.eye_doctor)) == 0
    assert _call(tenant, lambda s: to_pay(s, world.physician)) == 500       # today's visit used that part


def test_only_an_administrator_changes_parts_and_only_the_desk_reads():
    from app.main import app
    from tests.test_operations_manager_role import _roles
    roles = {(m, r.path): _roles(r.dependant) for r in app.routes for m in getattr(r, "methods", ())
             if "package" in r.path}
    assert roles[("PUT", "/api/v1/tariff/services/{service_id}/package")] == {"hospital_admin"}
    assert roles[("GET", "/api/v1/patient-packages")] == {"receptionist", "billing_officer", "hospital_admin"}
    assert roles[("POST", "/api/v1/patient-packages/{package_id}/valid-until")] == {"billing_officer", "hospital_admin"}


def test_the_migration_can_be_undone_while_nothing_was_sold():
    schema = f"r053_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        assert "patient_package_id" in _run(_columns(schema, "lab_orders"))
        _alembic(schema, "downgrade", "0151")
        assert "patient_package_id" not in _run(_columns(schema, "lab_orders"))
        assert "package_valid_days" not in _run(_columns(schema, "services"))
        _alembic(schema, "upgrade", "head")
        assert "patient_package_id" in _run(_columns(schema, "lab_orders"))
    finally:
        _run(_drop(schema))
