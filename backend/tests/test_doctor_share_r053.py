"""A-32 (HMS-R053): the share of consultants, on money received, month by month."""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.api.v1.billing import create_credit_note
from app.api.v1.doctor_share import close_share_month, my_share, procedure_shares, save_procedure_share, save_share_terms, share_statement, share_terms
from app.schemas.doctor_share import ProcedureShareIn, ShareClose, ShareTermsIn
from app.schemas.invoice import CreditNoteCreate
from app.models.tenant.doctor_share import DoctorShareTerms
from app.services import doctor_share as svc
from app.services.doctor_share import earned, split
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _open, _pay, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _columns, _drop, _exec, _fetch, _register, _run
from tests.test_packages_r053 import _bill_of, _define, _doctor, _hospital, _package, _sell, _test  # noqa: F401
from tests.test_tariff_screens_r043 import _charge, _lines, _new
from tests.test_token_desk_r011_r012 import _issue, _refused, _together

JAN, FEB, MAR, APR = (date(2026, m, 1) for m in (1, 2, 3, 4))


@pytest.fixture(autouse=True)
def _clean(tenant):  # noqa: F811
    for table in ("doctor_share_entries", "doctor_share_months", "doctor_share_terms", "procedure_shares"):
        _run(_exec(tenant[0], f"DELETE FROM {table}"))


def _at(day, hour=10):
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)


def _agree(t, doctor, monthly=0, hospital=25, kind="percent", since=JAN, guaranteed=True):
    return _call(t, lambda s: save_share_terms(doctor, ShareTermsIn(
        effective_from=since, is_consultant=True, monthly_amount=D(str(monthly)), guaranteed=guaranteed, hospital_kind=kind, hospital_part=D(str(hospital))),
        session=s, current_user=_user(t, "hospital_admin")))


def _row(t, month, doctor):
    return {r["doctor_id"]: r for r in _month(t, month)["doctors"]}.get(doctor)


def _month(t, month, doctor=None):
    return _call(t, lambda s: share_statement(month, doctor_id=doctor, session=s, _={}))


def _share(t, month, doctor):
    return {r["doctor_id"]: r["share"] for r in _month(t, month)["doctors"]}.get(doctor, D(0))


def _close(t, month, total=None):
    total = _month(t, month)["total"] if total is None else total
    return _call(t, lambda s: close_share_month(ShareClose(month=month, expected_total=total), session=s, current_user=_user(t)))


def _visited(t, doctor, day, patient=None, done=None, status="CLOSED"):
    """A visit registered on ``day`` whose consultation was completed (by default the same day)."""
    token = _issue(t, doctor, patient)
    _run(_exec(t[0], "UPDATE visits SET registered_at = :r, consultation_completed_at = :c, status = :s WHERE id = :v",
               r=_at(day, 4), c=_at(done or day, 6), s=status, v=token.visit_id))
    return token


def _money(t, bill, day, amount=None):
    """Paid at the desk on ``day``."""
    cashier = _user(t)
    _open(t, cashier)
    seen = {r["id"] for r in _run(_fetch(t[0], "SELECT id FROM payments WHERE invoice_id = :i", i=bill))}
    _pay(t, bill, cashier, amount=amount)
    for row in _run(_fetch(t[0], "SELECT id FROM payments WHERE invoice_id = :i", i=bill)):
        if row["id"] not in seen:
            _run(_exec(t[0], "UPDATE payments SET paid_at = :a WHERE id = :p", a=_at(day), p=row["id"]))


def _refund(t, bill, day, line=None, amount=None):
    cashier = _user(t)
    _open(t, cashier, 5000)
    note = _call(t, lambda s: create_credit_note(bill, CreditNoteCreate(
        reason="Not satisfied", lines=[{"invoice_line_id": line, "amount": amount}] if line else None), session=s, current_user=cashier))
    _run(_exec(t[0], "UPDATE credit_notes SET created_at = :a WHERE id = :n", a=_at(day), n=note["id"]))


def _seen_and_paid(t, doctor, day, **kw):
    token = _visited(t, doctor, day, **kw)
    _money(t, _bill_of(t, token)["id"], day)
    return token


FEE = (D(1000), False)


def test_the_example_of_the_hospital():
    """50,000 a month, fee 1,000, the hospital keeps 250 after it: 50 patients in full, then 750 each."""
    own = DoctorShareTerms(monthly_amount=D(50000), hospital_kind="amount", hospital_part=D(250))
    parts = split(own, [FEE] * 60)
    assert (parts[:50], parts[50:]) == ([D(1000)] * 50, [D(750)] * 10)
    own.guaranteed = True
    assert (earned(own, [FEE] * 30), earned(own, [FEE] * 51)) == (D(50000), D(50750))
    own.hospital_kind, own.hospital_part = "percent", D(25)
    assert sum(split(own, [FEE] * 60)) == D(57500)
    own.monthly_amount = D(1500)        # the fee that crosses it is shared only for what is beyond
    assert split(own, [FEE] * 3) == [D(1000), D(875), D(750)]
    own.hospital_kind, own.hospital_part = "amount", D(700)
    assert split(own, [FEE] * 3) == [D(1000), D(500), D(300)]
    own.monthly_amount, own.hospital_part = D(1500), D(250)         # 800 of a package count towards it, and stay whole after it
    assert split(own, [FEE, (D(800), True), FEE, (D(800), True)]) == [D(1000), D(800), D(750), D(800)]


def test_a_month_of_a_consultant(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 1000)
    _agree(tenant, doctor, 2000, 250, "amount")
    assert _row(tenant, JAN, doctor)["fixed"] == D(2000)        # nobody came, the fixed amount is due
    first = _seen_and_paid(tenant, doctor, JAN)
    row = _row(tenant, JAN, doctor)
    assert (row["patients"], row["consultation"], row["fixed"], row["share"]) == (1, D(1000), D(1000), D(2000))
    for _n in range(2):
        last = _seen_and_paid(tenant, doctor, JAN + timedelta(days=1))
    row = _row(tenant, JAN, doctor)
    assert (row["patients"], row["fees"], row["fixed"], row["share"]) == (3, D(3000), 0, D(2750))
    assert _close(tenant, JAN)["total"] == D(2750)
    _agree(tenant, doctor, 2000, 250, "amount", since=FEB, guaranteed=False)
    _refund(tenant, _bill_of(tenant, last)["id"], FEB)
    assert (_share(tenant, JAN, doctor), _share(tenant, FEB, doctor)) == (D(2750), D(-750))     # January with 2 patients: 2000
    _refund(tenant, _bill_of(tenant, first)["id"], FEB)
    assert _share(tenant, FEB, doctor) == D(-750)                   # with 1 patient still 2000, the fixed amount


def test_the_full_fee_counts_whatever_was_taken_off(tenant):  # noqa: F811
    from tests.test_health_cards_r053 import _holder
    doctor, service = _doctor(tenant, 1000)
    _agree(tenant, doctor)
    _run(_exec(tenant[0], "UPDATE services SET gst_rate = 18 WHERE id = :s", s=service))
    token = _visited(tenant, doctor, JAN)
    bill = _bill_of(tenant, token)["id"]
    _call(tenant, lambda s: _discount(s, bill, 400))
    _money(tenant, bill, JAN)
    assert _share(tenant, JAN, doctor) == D(750)
    [line] = _lines(tenant, bill)
    _refund(tenant, bill, JAN, line.id, D(100))                  # part of it: the hospital's
    assert _share(tenant, JAN, doctor) == D(750)
    patient, _card = _holder(tenant, consultation_percent=0, free_consultations=1)
    _visited(tenant, doctor, JAN, patient=patient)                  # free with the card
    assert _row(tenant, JAN, doctor)["patients"] == 2 and _share(tenant, JAN, doctor) == D(1500)


def test_a_free_follow_up_and_other_charges_do_not_count(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 1000)
    _agree(tenant, doctor)
    token = _visited(tenant, doctor, JAN)
    _charge(tenant, token.visit_id, {"service_id": _test(tenant, 400)[1]})
    _charge(tenant, token.visit_id, {"service_id": _new(tenant, 300).id})
    for row in _run(_fetch(tenant[0], "SELECT id FROM invoices WHERE visit_id = :v", v=token.visit_id)):
        _money(tenant, row["id"], JAN)
    free = _bill_of(tenant, _visited(tenant, doctor, JAN))["id"]
    _run(_exec(tenant[0], "UPDATE invoice_lines SET discount = rate, taxable_value = 0, total = 0 WHERE invoice_id = :i", i=free))
    _run(_exec(tenant[0], "UPDATE invoices SET total = 0, status = 'paid' WHERE id = :i", i=free))
    assert (_row(tenant, JAN, doctor)["patients"], _share(tenant, JAN, doctor)) == (1, D(750))


async def _discount(s, bill, amount):
    from app.models.tenant.invoice import Invoice
    from app.services.billing_controls import apply_discount
    await apply_discount(s, await s.get(Invoice, bill), D(amount))
    await s.commit()


def test_money_and_work_both_have_to_be_there(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 500)
    _agree(tenant, doctor, 0, 30)
    paid_early = _visited(tenant, doctor, FEB, done=FEB)
    _money(tenant, _bill_of(tenant, paid_early)["id"], JAN + timedelta(days=20))        # paid online while booking
    assert (_share(tenant, JAN, doctor), _share(tenant, FEB, doctor)) == (0, D("350.00"))
    owed = _bill_of(tenant, _visited(tenant, doctor, FEB))["id"]
    _money(tenant, owed, FEB + timedelta(days=27), 200)         # not all of it yet
    _money(tenant, owed, MAR + timedelta(days=5))
    assert (_share(tenant, FEB, doctor), _share(tenant, MAR, doctor)) == (D("350.00"), D("350.00"))
    waiting = _visited(tenant, doctor, MAR, status="WAITING_FOR_DOCTOR")
    _money(tenant, _bill_of(tenant, waiting)["id"], MAR)
    assert _share(tenant, MAR, doctor) == D("350.00")


def test_the_last_evening_of_the_month_counts_in_hospital_time(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 100)
    _agree(tenant, doctor, 0, 30)
    token = _visited(tenant, doctor, date(2026, 1, 31))
    _money(tenant, _bill_of(tenant, token)["id"], JAN)
    _run(_exec(tenant[0], "UPDATE payments SET paid_at = '2026-01-31T19:00:00+00' WHERE invoice_id = :i", i=_bill_of(tenant, token)["id"]))
    assert (_share(tenant, JAN, doctor), _share(tenant, FEB, doctor)) == (0, D("70.00"))      # 00:30 on 1 February in India


def test_who_completed_the_consultation_gets_it_with_their_own_rate(tenant):  # noqa: F811
    booked, took_over = _doctor(tenant, 500)[0], _doctor(tenant, 800)[0]
    _agree(tenant, booked, 0, 30)
    _agree(tenant, took_over, 0, 60)
    token = _seen_and_paid(tenant, booked, JAN)
    _run(_exec(tenant[0], "UPDATE visits SET doctor_id = :d WHERE id = :v", d=took_over, v=token.visit_id))
    assert (_share(tenant, JAN, booked), _share(tenant, JAN, took_over)) == (0, D("200.00"))


def test_a_later_charge_does_not_take_the_consultations_money(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 500)
    _agree(tenant, doctor, 0, 30)
    token = _seen_and_paid(tenant, doctor, JAN)
    _charge(tenant, token.visit_id, {"service_id": _new(tenant, 1500).id})
    assert _share(tenant, JAN, doctor) == D("350.00")


def test_a_procedure_counts_for_the_doctor_who_did_it(tenant):  # noqa: F811
    from app.models.tenant.procedure_order import ProcedureOrder
    from app.services import procedure_orders
    doctor, _ = _doctor(tenant, 0)
    _agree(tenant, doctor)
    [login] = _run(_fetch(tenant[0], "SELECT user_id FROM doctors WHERE id = :d", d=doctor))
    for performer, share in ((login["user_id"], D("150.00")), (uuid.uuid4(), D("150.00"))):      # the second by a nurse
        token = _visited(tenant, doctor, JAN)
        service = _new(tenant, 300).id
        part = {"effective_from": JAN, "doctor_kind": "percent", "doctor_part": D(50)}
        _call(tenant, lambda s: save_procedure_share(service, ProcedureShareIn(**part), session=s, current_user=_user(tenant, "hospital_admin")))

        async def order(s):
            from app.models.tenant.visit import Visit
            await s.execute(__import__("sqlalchemy").text("UPDATE visits SET status = 'IN_CONSULTATION' WHERE id = :v"), {"v": token.visit_id})
            made = await procedure_orders.order_procedure(s, await s.get(Visit, token.visit_id), service_id=service, qty=1, notes=None, ordered_by=performer)
            invoice, _line = await procedure_orders.bill(s, made, billed_by=performer)
            await s.commit()
            return made.id, invoice.id
        order_id, invoice_id = _call(tenant, order)
        _money(tenant, invoice_id, JAN)
        assert _share(tenant, JAN, doctor) == (0 if performer == login["user_id"] else D("150.00"))      # not done yet

        async def done(s):
            await procedure_orders.mark_done(s, await s.get(ProcedureOrder, order_id), performed_by=performer)
            await s.commit()
        _call(tenant, done)
        _run(_exec(tenant[0], "UPDATE procedure_orders SET performed_at = :a WHERE id = :o", a=_at(JAN), o=order_id))
        assert _share(tenant, JAN, doctor) == share
    listed = {r["service_id"]: r for r in _call(tenant, lambda s: procedure_shares(session=s, _={}))}
    assert listed[service]["current"].doctor_part == D(50)


def test_a_consultation_in_a_package_brings_the_packages_fixed_amount(tenant):  # noqa: F811
    doctor, service = _doctor(tenant, 500)
    _agree(tenant, doctor, 0, 30)
    package = _package(tenant, {"service_id": service}, price=2000)
    from app.api.v1 import tariff as api
    from app.schemas.tariff import PackageDefinitionIn
    _call(tenant, lambda s: api.save_package(package.id, PackageDefinitionIn(parts=[{"service_id": service}], doctor_amount=D(250)), session=s,
                                             current_user=_user(tenant, "hospital_admin")))
    token = _visited(tenant, doctor, JAN)
    bill = _sell(tenant, token.visit_id, package)
    _define(tenant, package.id, {"service_id": service})            # back to nothing, for later sales
    assert _share(tenant, JAN, doctor) == 0
    _money(tenant, bill.id, JAN)
    [row] = _month(tenant, JAN)["doctors"]
    assert (row["package"], row["consultation"], row["share"]) == (D("250.00"), 0, D("250.00"))
    _close(tenant, JAN)
    _refund(tenant, bill.id, FEB)
    assert _share(tenant, FEB, doctor) == D("-250.00")


def test_a_package_consultation_counts_towards_the_fixed_amount_and_can_be_the_fee_less_a_percentage(tenant):  # noqa: F811
    from app.api.v1 import tariff as api
    from app.schemas.tariff import PackageDefinitionIn
    doctor, service = _doctor(tenant, 1000)
    _agree(tenant, doctor, 1500, 250, "amount")
    package = _package(tenant, {"service_id": service}, price=2000)
    saved = _call(tenant, lambda s: api.save_package(package.id, PackageDefinitionIn(parts=[{"service_id": service}], doctor_less=D(20)), session=s,
                                                     current_user=_user(tenant, "hospital_admin")))
    assert (saved["doctor_less"], saved["doctor_amount"]) == (D(20), 0)
    with pytest.raises(ValueError):
        PackageDefinitionIn(parts=[], doctor_amount=D(5), doctor_less=D(5))
    token = _visited(tenant, doctor, JAN)
    bill = _sell(tenant, token.visit_id, package)
    _define(tenant, package.id, {"service_id": service})            # a change counts for later sales only
    _money(tenant, bill.id, JAN)
    row = _row(tenant, JAN, doctor)
    assert (row["package"], row["fixed"], row["share"]) == (D(800), D(700), D(1500))        # filled up to the fixed amount, not on top of it
    _seen_and_paid(tenant, doctor, JAN + timedelta(days=1))
    row = _row(tenant, JAN, doctor)
    assert (row["package"], row["consultation"], row["fixed"], row["share"]) == (D(800), D(750), 0, D(1550))
    _close(tenant, JAN)
    _refund(tenant, bill.id, FEB)
    assert _row(tenant, FEB, doctor)["package"] == D(-50)           # without it January would have brought 1,500


def test_new_terms_count_from_their_month(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 100)
    _agree(tenant, doctor, 0, 50)
    _agree(tenant, doctor, 0, 20, since=FEB)
    for month, share in ((JAN, 50), (FEB, 80)):
        _seen_and_paid(tenant, doctor, month)
        assert _share(tenant, month, doctor) == D(share)
    _close(tenant, JAN)
    assert "January 2026 is closed" in _refused(lambda: _agree(tenant, doctor, 0, 90), 409)
    _agree(tenant, doctor, 0, 10, since=FEB)


def test_a_closed_month_is_not_paid_when_the_doctor_becomes_a_consultant_later(tenant):  # noqa: F811
    doctor, other = _doctor(tenant, 100)[0], _doctor(tenant, 100)[0]
    _agree(tenant, other)
    _seen_and_paid(tenant, doctor, JAN)
    assert _month(tenant, JAN)["doctors"] == []
    _close(tenant, JAN)
    _agree(tenant, doctor, since=FEB)
    assert _month(tenant, FEB)["doctors"] == []
    listed = {r["doctor_id"]: r for r in _call(tenant, lambda s: share_terms(session=s, _={}))}
    assert listed[doctor]["current"].hospital_part == D(25)


def test_months_are_closed_in_order_once_and_stay(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 100)
    _agree(tenant, doctor, 0, 30)
    token = _seen_and_paid(tenant, doctor, JAN)
    _refused(lambda: _close(tenant, JAN, 1), 409)
    assert _month(tenant, JAN)["can_close"] is True
    assert _close(tenant, JAN)["closed_at"] is not None
    assert "closed already" in _refused(lambda: _close(tenant, JAN), 409)
    assert "Close February 2026 first" in _refused(lambda: _close(tenant, MAR), 409)
    this_month = svc.first_of(_call(tenant, svc.hospital_today))
    assert _month(tenant, this_month)["can_close"] is False
    assert _refused(lambda: _close(tenant, this_month), 409)
    extra = _visited(tenant, doctor, JAN + timedelta(days=5))
    _money(tenant, _bill_of(tenant, extra)["id"], JAN + timedelta(days=5))      # comes in late, dated in a closed month
    assert (_share(tenant, JAN, doctor), _share(tenant, FEB, doctor)) == (D("70.00"), D("70.00"))
    assert token.visit_id


def test_what_came_before_the_first_closed_month_is_not_paid_again(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 100)
    _agree(tenant, doctor, 0, 30)
    old = _seen_and_paid(tenant, doctor, JAN)       # January was settled outside HMS
    _close(tenant, FEB)
    assert _share(tenant, MAR, doctor) == 0
    _refund(tenant, _bill_of(tenant, old)["id"], MAR)
    assert _share(tenant, MAR, doctor) == D("-70.00")


def test_two_people_closing_at_once_make_one_statement(tenant):  # noqa: F811
    doctor, _ = _doctor(tenant, 100)
    _agree(tenant, doctor, 0, 30)
    _seen_and_paid(tenant, doctor, JAN)
    total = _month(tenant, JAN)["total"]
    made = _run(_together(tenant[0], *([lambda s: close_share_month(ShareClose(month=JAN, expected_total=total), session=s, current_user=_user(tenant))] * 3)))
    assert sorted(getattr(m, "status_code", 200) if isinstance(m, Exception) else 200 for m in made) == [200, 409, 409], made
    assert len(_run(_fetch(tenant[0], "SELECT 1 FROM doctor_share_entries WHERE kind <> 'none'"))) == 1


def test_a_doctor_sees_only_their_own_statement(tenant):  # noqa: F811
    mine, other = _doctor(tenant, 100)[0], _doctor(tenant, 900)[0]
    for doctor in (mine, other):
        _agree(tenant, doctor, 0, 30)
        _seen_and_paid(tenant, doctor, JAN)
    [login] = _run(_fetch(tenant[0], "SELECT user_id FROM doctors WHERE id = :d", d=mine))
    seen = _call(tenant, lambda s: my_share(JAN, session=s, current_user={**_user(tenant, "doctor"), "sub": str(login["user_id"])}))
    assert ([r["doctor_id"] for r in seen["doctors"]], seen["total"], len(seen["lines"]), seen["can_close"]) == ([mine], D("70.00"), 1, False)
    assert seen["lines"][0]["uhid"] and "patient_name" not in seen["lines"][0]
    assert _month(tenant, JAN)["lines"] == [] and len(_month(tenant, JAN, other)["lines"]) == 1


def test_roles_and_input():
    from app.main import app
    from tests.test_operations_manager_role import _roles
    roles = {(m, r.path): _roles(r.dependant) for r in app.routes for m in getattr(r, "methods", ()) if "/doctor-share" in r.path}
    finance = {"billing_officer", "hospital_admin"}
    assert roles == {("GET", "/api/v1/doctor-share/terms"): finance, ("PUT", "/api/v1/doctor-share/terms/{doctor_id}"): {"hospital_admin"},
                     ("GET", "/api/v1/doctor-share/procedures"): finance, ("PUT", "/api/v1/doctor-share/procedures/{service_id}"): {"hospital_admin"},
                     ("GET", "/api/v1/doctor-share/statement"): finance, ("GET", "/api/v1/doctor-share/mine"): {"doctor"},
                     ("POST", "/api/v1/doctor-share/close"): finance}
    for schema, bad in ((ShareClose, {"month": date(2026, 1, 2), "expected_total": 0}),
                        (ShareTermsIn, {"effective_from": JAN, "is_consultant": False, "monthly_amount": 5}),      # never for a resident
                        (ShareTermsIn, {"effective_from": date(2026, 1, 9), "is_consultant": True}),
                        (ShareTermsIn, {"effective_from": JAN, "is_consultant": True, "hospital_part": 101}),
                        (ProcedureShareIn, {"effective_from": JAN, "doctor_kind": "percent", "doctor_part": 101})):
        with pytest.raises(ValidationError):
            schema(**bad)


def test_the_migration_can_be_undone_until_a_month_is_closed():
    schema = f"r053s_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0153")
        assert not _run(_columns(schema, "doctor_share_terms")) and "doctor_amount" not in _run(_columns(schema, "patient_packages"))
        _alembic(schema, "upgrade", "head")
        assert "doctor_amount" in _run(_columns(schema, "patient_packages"))
    finally:
        _run(_drop(schema))
